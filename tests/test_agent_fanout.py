"""agent_fanout 的测试。

这里不联网：模型调用换成假 router，只验证「计划校验、工具作用域、工具循环、落盘」这几件事。
真实调用由 python tools/agent_fanout.py --plan plans/case_b_audit.json 负责。
"""

import json
from pathlib import Path

import pytest

import agent_fanout as fan
import model_router

REPO = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------ 工具

def test_read_file_inside_repo():
    out = fan.execute_tool("read_file", {"path": "README.md"})
    assert "content" in out and out["bytes"] > 0


def test_read_file_outside_repo_is_rejected():
    out = fan.execute_tool("read_file", {"path": "../../Windows/win.ini"})
    assert "error" in out and "仓库之外" in out["error"]


def test_unknown_tool_returns_error():
    out = fan.execute_tool("rm_rf", {})
    assert "error" in out


def test_run_gate_tool_returns_verdict():
    out = fan.execute_tool("run_gate", {
        "constraints": "cases/case_b_clock/constraints.json",
        "old": "cases/case_b_clock/old_device.json",
        "elf": "cases/case_b_clock/fw.elf",
        "device": "devices/stm32f407vgt6.json",
    })
    assert out["verdict"] == "PASS"


def test_tool_specs_shapes_differ_by_provider():
    a = fan.tool_specs_anthropic(["read_file"])
    o = fan.tool_specs_openai(["read_file"])
    assert a[0]["input_schema"]["type"] == "object"
    assert o[0]["type"] == "function" and o[0]["function"]["parameters"]["type"] == "object"


# ------------------------------------------------------------ 计划校验

def write_plan(tmp_path, agents):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"name": "t", "agents": agents}), encoding="utf-8")
    return path


def test_plan_rejects_unknown_role(tmp_path):
    path = write_plan(tmp_path, [{"role": "ghost", "task": "x"}])
    with pytest.raises(ValueError):
        fan.load_plan(path)


def test_plan_rejects_unknown_tool(tmp_path):
    path = write_plan(tmp_path, [{"role": "architect", "task": "x", "tools": ["nope"]}])
    with pytest.raises(ValueError):
        fan.load_plan(path)


def test_plan_rejects_missing_task(tmp_path):
    path = write_plan(tmp_path, [{"role": "architect"}])
    with pytest.raises(ValueError):
        fan.load_plan(path)


# ------------------------------------------------------------ 工具循环（假 router）

class FakeOpenAI:
    """第一轮要求调用 read_file，第二轮给出结论。"""

    def __init__(self):
        self.calls = 0

    def converse_openai(self, role, messages, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return model_router.ConverseResult(
                text="", blocks=[], stop_reason="tool_calls", provider="deepseek",
                model="fake", usage={}, latency_ms=1,
                tool_calls=[{"id": "c1", "type": "function",
                             "function": {"name": "read_file", "arguments": "{\"path\": \"README.md\"}"}}],
            )
        assert any(m.get("role") == "tool" for m in messages), "工具结果必须回灌给模型"
        return model_router.ConverseResult(
            text="done", blocks=[], stop_reason="stop", provider="deepseek",
            model="fake", usage={}, latency_ms=1,
        )


def test_run_agent_openai_loop_writes_files(tmp_path):
    result = fan.run_agent(
        {"role": "architect", "task": "读一下 README", "tools": ["read_file"]},
        FakeOpenAI(), tmp_path / "architect", max_turns=3,
    )
    assert result["error"] is None
    assert result["tool_calls"] == 1
    assert (tmp_path / "architect" / "answer.md").read_text(encoding="utf-8").strip() == "done"
    transcript = json.loads((tmp_path / "architect" / "transcript.json").read_text(encoding="utf-8"))
    assert len(transcript) == 2


class FakeAnthropic:
    """第一轮 tool_use，第二轮收尾。"""

    def __init__(self):
        self.calls = 0

    def converse(self, role, messages, **kwargs):
        self.calls += 1
        if self.calls == 1:
            blocks = [{"type": "tool_use", "id": "t1", "name": "list_files", "input": {"prefix": "tools"}}]
            return model_router.ConverseResult(
                text="", blocks=blocks, stop_reason="tool_use", provider="minimax",
                model="fake", usage={}, latency_ms=1,
            )
        return model_router.ConverseResult(
            text="ok", blocks=[{"type": "text", "text": "ok"}], stop_reason="end_turn",
            provider="minimax", model="fake", usage={}, latency_ms=1,
        )


def test_run_agent_anthropic_loop_writes_files(tmp_path):
    result = fan.run_agent(
        {"role": "runner", "task": "看看 tools 目录", "tools": ["list_files"]},
        FakeAnthropic(), tmp_path / "runner", max_turns=3,
    )
    assert result["error"] is None and result["provider"] == "minimax"
    assert result["tool_calls"] == 1
    assert (tmp_path / "runner" / "answer.md").exists()


def test_agent_error_is_captured_not_raised(tmp_path):
    class Boom:
        def converse_openai(self, *a, **k):
            raise RuntimeError("boom")

    result = fan.run_agent({"role": "architect", "task": "x", "tools": []}, Boom(),
                           tmp_path / "architect", max_turns=1)
    assert result["error"] and "boom" in result["error"]
