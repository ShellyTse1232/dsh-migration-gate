#!/usr/bin/env python3
"""agent_fanout —— 两个模型并行做各自擅长的子任务，各带工具、各自落盘。

解决的问题：一次迁移核查里，有几件事互不依赖——
  * 一边要"读懂"：翻约束、翻器件文件、找证据缺口（偏分析与代码逻辑）；
  * 另一边要"跑通"：连着调门禁工具、把输出汇总成结论（偏长链路工具编排）。
把它们串行做，用户就在等；交给同一个模型做，既慢又互相挤占上下文。
所以这里让两个模型各跑各的循环，互不等待。

分工写在 plan 里（不是写死在代码里）：
    {
      "name": "case-b-audit",
      "agents": [
        {"role": "architect", "task": "...", "tools": ["read_file", "list_files"]},
        {"role": "runner",    "task": "...", "tools": ["run_gate", "run_clock_tree", "run_fw_size"]}
      ]
    }

run_agent 不限制模型：role 决定厂商（architect→DeepSeek，runner→MiniMax），
两家的工具协议不同，这里分别用 OpenAI 的 tool_calls 与 Anthropic 的 tool_use。

用法：
    python tools/agent_fanout.py --plan plans/case_b_audit.json --run runs
    python tools/agent_fanout.py --plan ... --run runs --sequential   # 对照用

产物（每个 agent 一个子目录，互不覆盖）：
    runs/<时间戳>-fanout-<name>/
      fanout.json            这次并行的时间线、模型、工具调用数、耗时
      <role>/answer.md       该 agent 的最终结论
      <role>/transcript.json 逐轮：模型说了什么、调了什么工具、返回了什么
      <role>/llm/000N-*.json 每次模型调用的完整请求与响应
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import clock_tree as clock_mod
import fw_size as size_mod
import gate as gate_mod
import model_router

REPO = Path(__file__).resolve().parent.parent
MAX_READ_BYTES = 200_000


# ------------------------------------------------------------------ 落盘记录

class AgentRecorder:
    """ModelRouter 只要求 record_llm / record_event 两个方法，这里给每个 agent 一份。"""

    def __init__(self, directory: Path):
        self.dir = directory
        self.llm_dir = directory / "llm"
        self.llm_dir.mkdir(parents=True, exist_ok=True)
        self._seq = 0

    def record_llm(self, record: dict[str, Any]) -> Path:
        self._seq += 1
        path = self.llm_dir / f"{self._seq:04d}-{record['provider']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        return path

    def record_event(self, kind: str, data: dict[str, Any]) -> None:
        line = {"time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "kind": kind, "data": data}
        with (self.dir / "events.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ 工具

def _repo_path(raw: str) -> Path:
    path = (REPO / raw).resolve()
    if REPO not in path.parents and path != REPO:
        raise ValueError(f"拒绝访问仓库之外的路径：{raw}")
    return path


def _tool_read_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _repo_path(str(args.get("path", "")))
    if not path.is_file():
        return {"error": f"文件不存在：{args.get('path')}"}
    data = path.read_bytes()[:MAX_READ_BYTES]
    text = data.decode("utf-8", "replace")
    return {"path": str(path.relative_to(REPO)), "bytes": path.stat().st_size,
            "truncated": path.stat().st_size > MAX_READ_BYTES, "content": text}


def _tool_list_files(args: dict[str, Any]) -> dict[str, Any]:
    prefix = str(args.get("prefix", "")).strip("/")
    base = _repo_path(prefix or ".")
    if not base.is_dir():
        return {"error": f"目录不存在：{args.get('prefix')}"}
    out = []
    for p in sorted(base.rglob("*")):
        if p.is_file() and ".git" not in p.parts:
            out.append(str(p.relative_to(REPO)))
        if len(out) >= 200:
            break
    return {"prefix": prefix, "files": out}


def _tool_run_gate(args: dict[str, Any]) -> dict[str, Any]:
    constraints = _repo_path(str(args.get("constraints", "")))
    old = _repo_path(str(args["old"])) if args.get("old") else None
    elf = _repo_path(str(args["elf"])) if args.get("elf") else None
    device = _repo_path(str(args.get("device") or "devices/stm32f407vgt6.json"))
    return gate_mod.run(constraints, old, elf, device)


def _tool_run_clock_tree(args: dict[str, Any]) -> dict[str, Any]:
    constraints = json.loads(_repo_path(str(args.get("constraints", ""))).read_text(encoding="utf-8"))
    device = json.loads(_repo_path(str(args.get("device") or "devices/stm32f407vgt6.json")).read_text(encoding="utf-8"))
    return clock_mod.evaluate(constraints, device)


def _tool_run_fw_size(args: dict[str, Any]) -> dict[str, Any]:
    elf = _repo_path(str(args.get("elf", "")))
    device = json.loads(_repo_path(str(args.get("device") or "devices/stm32f407vgt6.json")).read_text(encoding="utf-8"))
    constraints_path = _repo_path(str(args["constraints"])) if args.get("constraints") else None
    constraints = json.loads(constraints_path.read_text(encoding="utf-8")) if constraints_path else {}
    return size_mod.evaluate(elf, device, constraints)


TOOLS: dict[str, dict[str, Any]] = {
    "read_file": {
        "description": "读取仓库内的文本文件（最多 200KB），返回路径、大小与内容。",
        "schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        "handler": _tool_read_file,
    },
    "list_files": {
        "description": "列出仓库内某个目录前缀下的文件（最多 200 个）。",
        "schema": {"type": "object", "properties": {"prefix": {"type": "string"}}, "required": []},
        "handler": _tool_list_files,
    },
    "run_gate": {
        "description": "运行约束迁移门禁：型号、来源新鲜度、引脚占用与复用、固件适配、时钟与 CAN 位时序、固件体积六道判据，返回总判决与逐环节结果。",
        "schema": {"type": "object", "properties": {
            "constraints": {"type": "string"}, "old": {"type": "string"},
            "elf": {"type": "string"}, "device": {"type": "string"}}, "required": ["constraints"]},
        "handler": _tool_run_gate,
    },
    "run_clock_tree": {
        "description": "只跑时钟树与 CAN 位时序计算，返回各分频、VCO 与候选位时序。",
        "schema": {"type": "object", "properties": {
            "constraints": {"type": "string"}, "device": {"type": "string"}}, "required": ["constraints"]},
        "handler": _tool_run_clock_tree,
    },
    "run_fw_size": {
        "description": "只跑固件体积测量，返回 Flash/RAM 占用、余量与预留栈堆。",
        "schema": {"type": "object", "properties": {
            "elf": {"type": "string"}, "device": {"type": "string"}, "constraints": {"type": "string"}},
            "required": ["elf"]},
        "handler": _tool_run_fw_size,
    },
}


def tool_specs_anthropic(names: list[str]) -> list[dict[str, Any]]:
    return [{"name": n, "description": TOOLS[n]["description"], "input_schema": TOOLS[n]["schema"]}
            for n in names if n in TOOLS]


def tool_specs_openai(names: list[str]) -> list[dict[str, Any]]:
    return [{"type": "function",
             "function": {"name": n, "description": TOOLS[n]["description"], "parameters": TOOLS[n]["schema"]}}
            for n in names if n in TOOLS]


def execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOLS:
        return {"error": f"未知工具：{name}"}
    try:
        return TOOLS[name]["handler"](args or {})
    except Exception as exc:  # 工具失败要让模型看见，而不是把整个 agent 打挂
        return {"error": f"{type(exc).__name__}: {exc}"}


# ------------------------------------------------------------------ 单个 agent

def run_agent(spec: dict[str, Any], router: model_router.ModelRouter, out_dir: Path,
              max_turns: int = 6) -> dict[str, Any]:
    role = spec["role"]
    provider = model_router.ROLES[role]["provider"]
    task = spec["task"]
    tool_names = spec.get("tools") or []
    system = spec.get("system")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "llm").mkdir(exist_ok=True)

    started = time.time()
    transcript: list[dict[str, Any]] = []
    final_text = ""
    error = None
    used_tools: list[dict[str, Any]] = []

    try:
        if provider == "minimax":
            final_text, transcript, used_tools = _loop_anthropic(router, role, task, system, tool_names,
                                                                 max_turns, transcript, used_tools)
        else:
            final_text, transcript, used_tools = _loop_openai(router, role, task, system, tool_names,
                                                              max_turns, transcript, used_tools)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    elapsed_ms = int((time.time() - started) * 1000)
    (out_dir / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
    (out_dir / "answer.md").write_text((final_text or "").strip() + "\n", encoding="utf-8", newline="\n")
    return {"role": role, "provider": provider, "model": model_router.ROLES[role]["model"],
            "task": task, "tools": tool_names, "turns": len(transcript), "tool_calls": len(used_tools),
            "elapsed_ms": elapsed_ms, "final_text": final_text, "error": error,
            "dir": str(out_dir)}


def _loop_anthropic(router, role, task, system, tool_names, max_turns, transcript, used_tools):
    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    tools = tool_specs_anthropic(tool_names)
    final_text = ""
    for _ in range(max_turns):
        reply = router.converse(role, messages, system=system, tools=tools or None, max_tokens=2048)
        transcript.append({"text": reply.text, "stop_reason": reply.stop_reason,
                           "record": str(reply.record_path) if reply.record_path else None})
        messages.append({"role": "assistant", "content": reply.blocks})
        if reply.stop_reason != "tool_use":
            final_text = reply.text
            break
        results = []
        for block in reply.blocks:
            if block.get("type") != "tool_use":
                continue
            output = execute_tool(block.get("name", ""), block.get("input") or {})
            used_tools.append({"name": block.get("name"), "input": block.get("input")})
            results.append({"type": "tool_result", "tool_use_id": block.get("id"),
                            "content": json.dumps(output, ensure_ascii=False)[:20000]})
        if not results:
            final_text = reply.text
            break
        messages.append({"role": "user", "content": results})
    return final_text, transcript, used_tools


def _loop_openai(router, role, task, system, tool_names, max_turns, transcript, used_tools):
    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    tools = tool_specs_openai(tool_names)
    final_text = ""
    for _ in range(max_turns):
        reply = router.converse_openai(role, messages, system=system, tools=tools or None, max_tokens=2048)
        transcript.append({"text": reply.text, "finish_reason": reply.stop_reason,
                           "tool_calls": reply.tool_calls,
                           "record": str(reply.record_path) if reply.record_path else None})
        if not reply.tool_calls:
            final_text = reply.text
            break
        messages.append({"role": "assistant", "content": reply.text or "",
                         "tool_calls": reply.tool_calls})
        for call in reply.tool_calls:
            fn = call.get("function") or {}
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            output = execute_tool(name, args)
            used_tools.append({"name": name, "input": args})
            messages.append({"role": "tool", "tool_call_id": call.get("id"),
                             "content": json.dumps(output, ensure_ascii=False)[:20000]})
    return final_text, transcript, used_tools


# ------------------------------------------------------------------ 并行编排

def load_plan(path: Path) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    agents = plan.get("agents") or []
    if not agents:
        raise ValueError("plan 里没有 agents")
    for agent in agents:
        if agent.get("role") not in model_router.ROLES:
            raise ValueError(f"未知角色：{agent.get('role')}（可选：{', '.join(model_router.ROLES)}）")
        if not agent.get("task"):
            raise ValueError(f"角色 {agent['role']} 缺少 task")
        for name in agent.get("tools") or []:
            if name not in TOOLS:
                raise ValueError(f"未知工具：{name}")
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="两个模型并行跑各自子任务，各带工具、各自落盘")
    ap.add_argument("--plan", required=True, help="任务计划 JSON")
    ap.add_argument("--run", default=str(REPO / "runs"), help="运行记录根目录")
    ap.add_argument("--sequential", action="store_true", help="顺序执行（对照并行用）")
    args = ap.parse_args(argv)

    plan = load_plan(Path(args.plan))
    name = plan.get("name") or "fanout"
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = Path(args.run) / f"{stamp}-fanout-{name}"
    run_dir.mkdir(parents=True, exist_ok=True)

    started = time.time()
    results: list[dict[str, Any]] = []

    def worker(agent: dict[str, Any]) -> dict[str, Any]:
        out_dir = run_dir / agent["role"]
        recorder = AgentRecorder(out_dir)
        router = model_router.ModelRouter(recorder=recorder)
        result = run_agent(agent, router, out_dir, max_turns=int(plan.get("max_turns", 6)))
        recorder.record_event("agent_done", {"role": agent["role"], "elapsed_ms": result["elapsed_ms"],
                                             "tool_calls": result["tool_calls"], "error": result["error"]})
        return result

    if args.sequential:
        for agent in plan["agents"]:
            results.append(worker(agent))
    else:
        with futures.ThreadPoolExecutor(max_workers=len(plan["agents"])) as pool:
            results.extend(pool.map(worker, plan["agents"]))

    elapsed_ms = int((time.time() - started) * 1000)
    summary = {"name": name, "started_at": stamp, "elapsed_ms": elapsed_ms,
               "parallel": not args.sequential, "agents": results}
    (run_dir / "fanout.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8", newline="\n")

    print(f"并行完成：{len(results)} 个 agent，总耗时 {elapsed_ms} ms（{'顺序' if args.sequential else '并行'}）")
    for r in results:
        status = "ERR" if r["error"] else "ok "
        print(f"  [{status}] {r['role']:<10} {r['provider']}/{r['model']:<16} "
              f"{r['elapsed_ms']:>6} ms  工具调用 {r['tool_calls']}  轮次 {r['turns']}")
        if r["error"]:
            print(f"         {r['error']}")
    print(f"记录目录：{run_dir}")
    return 0 if all(not r["error"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
