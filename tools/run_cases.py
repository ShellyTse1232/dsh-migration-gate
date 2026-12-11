#!/usr/bin/env python3
"""run_cases —— 把 cases/ 下的每个案例跑一遍，出验收表。

为什么要有这个："可运行"不等于"跑过一次"。把每个案例的预期判决写在 case.json 里，
跑完自动比对，对不上就非零退出。这样结论不依赖任何人的口头保证，只需要跑这一条命令。

案例目录约定：
    cases/<id>/case.json      案例定义（输入路径、预期判决、为什么这么预期）
    cases/<id>/constraints.json
    cases/<id>/old_device.json   （可选）
    cases/<id>/fw.elf            （可选）

case.json:
{
  "title": "案例 A：型号错配拦截",
  "description": "……",
  "constraints": "constraints.json",
  "old": "old_device.json",
  "elf": "fw.elf",
  "device": "../../devices/stm32f407vgt6.json",
  "expect": {"verdict": "FAIL", "stages": {"型号一致性": "FAIL"}}
}

用法：
    python tools/run_cases.py            # 跑全部并生成 cases/ACCEPTANCE.md
    python tools/run_cases.py --check    # 只比对，不写文件（CI 用）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gate as gate_mod

REPO = Path(__file__).resolve().parent.parent
CASES = REPO / "cases"
BT = chr(96)


def load_case(case_dir: Path) -> dict:
    spec = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    spec["_dir"] = case_dir
    return spec


def resolve(case_dir: Path, rel: str | None) -> Path | None:
    if not rel:
        return None
    # case.json 里的相对路径一律相对案例目录解析。
    return (case_dir / rel).resolve()


def run_one(case_dir: Path) -> dict:
    spec = load_case(case_dir)
    constraints = resolve(case_dir, spec.get("constraints"))
    old = resolve(case_dir, spec.get("old"))
    new = resolve(case_dir, spec.get("new"))
    elf = resolve(case_dir, spec.get("elf"))
    device = resolve(case_dir, spec.get("device") or "../../devices/stm32f407vgt6.json")

    if constraints is None or not constraints.is_file():
        return {"id": case_dir.name, "title": spec.get("title", case_dir.name),
                "error": f"约束文件不存在：{constraints}", "expect": spec.get("expect", {}),
                "actual": None, "stages": {}, "match": False}

    report = gate_mod.run(constraints, old, elf, device, new)
    actual = report["verdict"]
    stages = {s["stage"]: ("跳过" if s.get("skipped") else s["verdict"]) for s in report["stages"]}

    expect = spec.get("expect", {})
    expect_verdict = expect.get("verdict")
    expect_stages = expect.get("stages", {})

    stage_ok = all(stages.get(k) == v for k, v in expect_stages.items())
    match = (expect_verdict is None or actual == expect_verdict) and stage_ok

    return {
        "id": case_dir.name,
        "title": spec.get("title", case_dir.name),
        "description": spec.get("description", ""),
        "expect": expect,
        "actual": actual,
        "stages": stages,
        "match": match,
        "report": report,
    }


def render_table(results: list[dict]) -> str:
    L = ["| 案例 | 预期 | 实际 | 逐环节 | 结论 |", "| --- | --- | --- | --- | --- |"]
    for r in results:
        if r.get("error"):
            L.append(f"| {r['title']} | - | - | - | 无法运行：{r['error']} |")
            continue
        stages = "；".join(f"{k}={v}" for k, v in r["stages"].items())
        mark = "一致" if r["match"] else "**不一致**"
        L.append(f"| {r['title']} | {r['expect'].get('verdict', '-')} | {r['actual']} | {stages} | {mark} |")
    return chr(10).join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="跑全部案例并核对预期判决")
    ap.add_argument("--check", action="store_true", help="只比对，不写 ACCEPTANCE.md")
    args = ap.parse_args(argv)

    if not CASES.is_dir():
        print(f"没有 cases 目录：{CASES}")
        return 1

    case_dirs = sorted(p for p in CASES.iterdir() if (p / "case.json").is_file())
    if not case_dirs:
        print("cases/ 下没有找到任何 case.json")
        return 1

    results = [run_one(d) for d in case_dirs]
    table = render_table(results)

    print(table)
    print()

    bad = [r for r in results if not r.get("match")]
    if not args.check:
        L = ["# 案例验收表", "",
             "由 " + BT * 3 + "python tools/run_cases.py" + BT * 3 + " 生成，不要手改。", "",
             table, ""]
        if bad:
            L += ["## 未通过的案例", ""]
            for r in bad:
                L.append(f"- {r['title']}：" + (r.get("error") or f"预期 {r['expect'].get('verdict')}，实际 {r['actual']}"))
            L.append("")
        (CASES / "ACCEPTANCE.md").write_text(chr(10).join(L), encoding="utf-8", newline="\n")
        print(f"已写入 {CASES / 'ACCEPTANCE.md'}")

    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())