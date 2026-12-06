#!/usr/bin/env python3
"""migrate —— 迁移核查流程：确定性判定在前，双模型分工在后。

分工的理由写在这里，不写在 PPT 里：
  * architect（DeepSeek）：读约束与判定，产出"该改什么"的迁移方案。文字与代码是它的活。
  * runner（MiniMax）：按方案逐项调用确定性工具核实，再把结果组织成结论。长链路是它的活。
  * 判决（gate.py）：谁都不能改。模型拿不到判决权——它连判决函数都调不到，只能读输出。

三条铁律：
  1. 模型输出永远不进 verdict 字段。
  2. runner 的每个数字都必须来自工具返回值，工具没给的一律 PENDING。
  3. 每一步都落盘：prompt、响应、工具调用、工具输出、耗时。删掉记录，报告就不成立。

用法：
    python tools/migrate.py --constraints constraints.json --old cases/case_a/old_device.json --run runs --label case-a
    python tools/migrate.py ... --no-llm        # 只跑确定性部分
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import clock_tree as clock_mod
import fw_size as size_mod
import gate as gate_mod
import model_router

REPO = Path(__file__).resolve().parent.parent
NL = chr(10)
BT = chr(96)

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"

ARCHITECT_SYSTEM = """你是嵌入式硬件改版迁移的架构师。
你不做任何物理计算：时钟频率、位时序、Flash/RAM 占用这些数字只能引用给定工具的输出。
你只负责回答三个问题：这次改版卡在哪、需要改什么、改完用什么证据证明。
输出必须是严格 JSON，不要 Markdown 代码块，不要 JSON 之外的任何文字。"""

ARCHITECT_SCHEMA = """{
  "summary": "一句话结论",
  "blocking": [{"stage": "环节名", "verdict": "PASS|FAIL|PENDING", "why": "为什么"}],
  "actions": [
    {"id": "A1", "title": "动作标题", "kind": "firmware|constraint|hardware",
     "detail": "具体要改什么", "verified_by": "clock_tree|fw_size|gate|manual"}
  ],
  "next_checks": ["下一步该补的输入或该跑的工具"]
}"""

RUNNER_SYSTEM = """你是迁移核验的执行引擎。
规则，违反任何一条都算失败：
1. 先调用工具，后下结论。没有工具输出支撑的数字，一个都不许写。
2. 工具返回 PENDING 就照抄 PENDING，不要替它猜一个值，也不要"合理化"成 PASS。
3. 你没有改判决的权力。总判决只以 run_gate 的输出为准。
4. 结论用中文，简短，逐条对应工具输出。"""

TOOLS: list[dict[str, Any]] = [
    {
        "name": "run_model_check",
        "description": "型号一致性门禁：比对目标主控型号与旧硬件描述里的实际型号。返回 PASS/FAIL/PENDING。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_clock_tree",
        "description": "时钟树与 CAN 位时序确定性计算：PLL 分频、总线频率、器件上限校验、CAN 采样点。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_fw_size",
        "description": "固件体积门禁：解析真实 ELF，返回 Flash/RAM 占用与余量、以及是否超预算。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_gate",
        "description": "总门禁：串起型号、时钟、体积三道校验，返回唯一的最终判决。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_constraints",
        "description": "读取本次迁移的约束文件（原样 JSON），用于确认输入是否填全。",
        "input_schema": {"type": "object", "properties": {}},
    },
]


def _inside_repo(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if REPO not in resolved.parents and resolved != REPO:
        raise SystemExit(f"拒绝访问仓库之外的路径：{resolved}")
    return resolved


class Inputs:
    def __init__(self, constraints: Path, old: Path | None, elf: Path | None, device: Path):
        self.constraints_path = _inside_repo(constraints)
        self.old_path = _inside_repo(old) if old else None
        self.elf_path = _inside_repo(elf) if elf else None
        self.device_path = _inside_repo(device)

        self.constraints = json.loads(self.constraints_path.read_text(encoding="utf-8"))
        self.device = json.loads(self.device_path.read_text(encoding="utf-8"))
        self.old_device = (json.loads(self.old_path.read_text(encoding="utf-8"))
                           if self.old_path and self.old_path.is_file() else None)

        # 只读一次：模型和报告看到的是同一份，不会因为中间被改而产生两套说法。
        self.gate_report = gate_mod.run(self.constraints_path, self.old_path, self.elf_path, self.device_path)
        self.clock_report = clock_mod.evaluate(self.constraints, self.device)
        self.size_report = size_mod.evaluate(self.elf_path, self.device, self.constraints)


def execute_tool(name: str, inputs: Inputs) -> dict[str, Any]:
    """工具都是零参数的：路径在启动时就固定，模型只能选跑哪个，不能选跑哪份。"""
    if name == "run_gate":
        return inputs.gate_report
    if name == "run_clock_tree":
        return inputs.clock_report
    if name == "run_fw_size":
        return inputs.size_report
    if name == "read_constraints":
        return inputs.constraints
    if name == "run_model_check":
        stage = next((s for s in inputs.gate_report["stages"] if s["stage"] == "型号一致性"), None)
        return stage or {"verdict": PENDING, "reason": "没有型号校验环节"}
    return {"error": f"未知工具：{name}"}


def architect_plan(router: model_router.ModelRouter, inputs: Inputs) -> dict[str, Any]:
    stages = [
        {"stage": s["stage"], "verdict": s["verdict"], "summary": s["summary"],
         "reasons": s.get("reasons", [])[:5]}
        for s in inputs.gate_report["stages"]
    ]
    payload = {
        "目标器件": inputs.constraints.get("target_mcu_model"),
        "旧硬件": (inputs.old_device or {}).get("mcu"),
        "时钟需求": inputs.constraints.get("clock_requirements"),
        "体积预算": inputs.constraints.get("memory_budget"),
        "门禁判定": {"verdict": inputs.gate_report["verdict"], "stages": stages},
    }
    prompt = (
        "下面是一次硬件改版迁移的输入与确定性门禁判定。请给出迁移方案，严格按给定 JSON 结构输出。"
        + NL + NL + BT * 3 + "json" + NL + json.dumps(payload, ensure_ascii=False, indent=2) + NL + BT * 3 + NL + NL
        + "输出结构：" + NL + ARCHITECT_SCHEMA
    )
    result = router.ask("architect", prompt, system=ARCHITECT_SYSTEM, max_tokens=2048, temperature=0.1)
    return {"raw_text": result.text, "model": f"{result.provider}/{result.model}",
            "latency_ms": result.latency_ms, "usage": result.usage,
            "parsed": _parse_json_object(result.text),
            "record": str(result.record_path) if result.record_path else None}


def _parse_json_object(text: str) -> dict[str, Any] | None:
    """模型偶尔会包一层代码块。剥掉再解析；真解析不了就返回 None，不编。"""
    cleaned = text.strip()
    if cleaned.startswith(BT * 3):
        parts = cleaned.split(NL, 1)
        cleaned = parts[1] if len(parts) > 1 else cleaned
        if cleaned.rstrip().endswith(BT * 3):
            cleaned = cleaned.rstrip()[:-3]
        cleaned = cleaned.strip()
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return None


def runner_loop(router: model_router.ModelRouter, inputs: Inputs, plan: dict[str, Any],
                recorder: model_router.RunRecorder, max_turns: int = 8) -> dict[str, Any]:
    plan_text = json.dumps(plan.get("parsed") or {"raw": plan.get("raw_text", "")}, ensure_ascii=False, indent=2)
    prompt = (
        "下面是架构师给出的迁移方案，以及你可以调用的工具。请先用工具把每一道判据核实一遍，再写结论。"
        + NL + NL + BT * 3 + "json" + NL + plan_text + NL + BT * 3 + NL + NL
        + "要求：至少调用 run_gate，并按方案需要调用其他工具；结论里每个判决都要能对应到工具输出。"
    )
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    turns: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    final_text = ""

    for _ in range(max_turns):
        reply = router.converse("runner", messages, system=RUNNER_SYSTEM, tools=TOOLS, max_tokens=2048)
        turns.append({"text": reply.text, "stop_reason": reply.stop_reason,
                      "record": str(reply.record_path) if reply.record_path else None})
        messages.append({"role": "assistant", "content": reply.blocks})

        if reply.stop_reason != "tool_use":
            final_text = reply.text
            break

        results: list[dict[str, Any]] = []
        for block in reply.blocks:
            if block.get("type") != "tool_use":
                continue
            name = block.get("name", "")
            output = execute_tool(name, inputs)
            tool_calls.append({"name": name, "input": block.get("input"), "id": block.get("id")})
            recorder.record_event("tool", {"name": name, "verdict": output.get("verdict")})
            results.append({
                "type": "tool_result",
                "tool_use_id": block.get("id"),
                "content": json.dumps(output, ensure_ascii=False),
            })
        if not results:
            final_text = reply.text
            break
        messages.append({"role": "user", "content": results})

    return {"turns": turns, "tool_calls": tool_calls, "final_text": final_text,
            "tool_call_count": len(tool_calls)}


def render_report(label: str, inputs: Inputs, plan: dict[str, Any] | None,
                  runner: dict[str, Any] | None, recorder: model_router.RunRecorder | None) -> str:
    gate_rep = inputs.gate_report
    L: list[str] = []
    L.append(f"# 迁移核查报告：{label}")
    L.append("")
    if recorder is not None:
        L.append(f"- 运行记录：{BT}{recorder.run_dir}{BT}")
    L.append(f"- 约束文件：{BT}{inputs.constraints_path}{BT}")
    L.append(f"- 旧硬件：{BT}{inputs.old_path}{BT}" if inputs.old_path else "- 旧硬件：未提供")
    L.append(f"- 固件产物：{BT}{inputs.elf_path}{BT}" if inputs.elf_path else "- 固件产物：未提供")
    L.append(f"- 器件常数：{BT}{inputs.device_path}{BT}")
    L.append("")
    L.append("## 一、总判决（确定性工具产出，模型无权修改）")
    L.append("")
    L.append(f"**{gate_rep['verdict']}**")
    L.append("")
    L.append("| 环节 | 判决 | 说明 |")
    L.append("| --- | --- | --- |")
    for s in gate_rep["stages"]:
        tag = "跳过" if s.get("skipped") else s["verdict"]
        L.append(f"| {s['stage']} | {tag} | {s['summary']} |")
    L.append("")

    if plan:
        L.append("## 二、迁移方案（DeepSeek / architect，未经验证）")
        L.append("")
        parsed = plan.get("parsed")
        if parsed:
            L.append(f"**{parsed.get('summary', '（无摘要）')}**")
            L.append("")
            blocking = parsed.get("blocking") or []
            if blocking:
                L.append("卡点：")
                for b in blocking:
                    L.append(f"- {b.get('verdict', '?')} {b.get('stage', '?')}：{b.get('why', '')}")
                L.append("")
            actions = parsed.get("actions") or []
            if actions:
                L.append("| 编号 | 动作 | 类型 | 具体内容 | 由谁验证 |")
                L.append("| --- | --- | --- | --- | --- |")
                for a in actions:
                    L.append(f"| {a.get('id', '')} | {a.get('title', '')} | {a.get('kind', '')} "
                             f"| {a.get('detail', '')} | {a.get('verified_by', '')} |")
                L.append("")
            nxt = parsed.get("next_checks") or []
            if nxt:
                L.append("下一步该补：")
                L.extend(f"- {n}" for n in nxt)
                L.append("")
        else:
            L.append("模型没有给出可解析的 JSON，原文如下（不当作结论）：")
            L.append("")
            L.append(plan.get("raw_text", "").strip())
            L.append("")

    if runner:
        L.append("## 三、执行记录（MiniMax / runner）")
        L.append("")
        if runner["tool_calls"]:
            L.append(f"工具调用 {runner['tool_call_count']} 次："
                     + "、".join(c["name"] for c in runner["tool_calls"]))
        else:
            L.append("未调用任何工具。")
        L.append("")
        L.append(runner["final_text"].strip() if runner.get("final_text") else "（执行引擎没有给出最终结论）")
        L.append("")

    L.append("## 四、复现")
    L.append("")
    rel = inputs.constraints_path.relative_to(REPO).as_posix()
    cmd = "python tools/migrate.py --constraints " + rel
    if inputs.old_path:
        cmd += " --old " + inputs.old_path.relative_to(REPO).as_posix()
    if inputs.elf_path:
        cmd += " --elf " + inputs.elf_path.relative_to(REPO).as_posix()
    L.append(cmd + " --no-llm")
    L.append("")
    L.append("带上模型时的完整命令与逐次调用记录见运行目录下的 run.json、llm/、events.jsonl。")
    return NL.join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="迁移核查：确定性判定 + DeepSeek/MiniMax 分工")
    ap.add_argument("--constraints", default=str(REPO / "constraints.json"))
    ap.add_argument("--old", default=None)
    ap.add_argument("--elf", default=None)
    ap.add_argument("--device", default=str(REPO / "devices" / "stm32f407vgt6.json"))
    ap.add_argument("--run", default=str(REPO / "runs"), help="运行记录根目录")
    ap.add_argument("--label", default=None, help="本次运行的标签，默认取约束文件所在目录名")
    ap.add_argument("--no-llm", action="store_true", help="只跑确定性部分，不调用任何模型")
    args = ap.parse_args(argv)

    inputs = Inputs(
        Path(args.constraints),
        Path(args.old) if args.old else None,
        Path(args.elf) if args.elf else None,
        Path(args.device),
    )
    label = args.label or inputs.constraints_path.parent.name or "run"

    recorder = None
    plan = None
    runner = None

    if not args.no_llm:
        recorder = model_router.RunRecorder.create(
            Path(args.run), label=label,
            extra={"constraints": str(inputs.constraints_path), "old": str(inputs.old_path),
                   "elf": str(inputs.elf_path), "device": str(inputs.device_path)},
        )
        router = model_router.ModelRouter(recorder=recorder)
        plan = architect_plan(router, inputs)
        runner = runner_loop(router, inputs, plan, recorder)
        recorder.write_artifact("plan.json", plan)
        recorder.write_artifact("runner.json", runner)
        recorder.write_artifact("gate.json", inputs.gate_report)

    report = render_report(label, inputs, plan, runner, recorder)

    if recorder is not None:
        path = recorder.write_artifact("REPORT.md", report)
        print(f"报告：{path}")

    print(report)
    return gate_mod.EXIT[inputs.gate_report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())