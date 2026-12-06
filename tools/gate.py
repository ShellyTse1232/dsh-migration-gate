#!/usr/bin/env python3
"""gate —— 把型号、时钟、体积三道校验串成一条流水线，出一个总判决。

判决规则（唯一的真相来源，别处不许自己下结论）：
    任一项 FAIL     → 总体 FAIL      （证伪优先，一票否决）
    否则任一项 PENDING → 总体 PENDING （无知不等于通过）
    全部 PASS       → 总体 PASS

退出码：PASS=0  FAIL=1  PENDING=2

用法：
    python tools/gate.py --constraints constraints.json --old cases/xxx/old_device.json
    python tools/gate.py --constraints ... --old ... --elf build/app.elf --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import clock_tree as clock_mod
import fw_size as size_mod

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"
EXIT = {PASS: 0, FAIL: 1, PENDING: 2}
RANK = {PASS: 0, PENDING: 1, FAIL: 2}

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 第一道：型号

def check_model(constraints: dict, old_device: dict) -> dict:
    """型号一致性。不一致=证伪，直接 FAIL；一致但没来源=PENDING。"""
    target = (constraints.get("target_mcu_model") or {})
    target_pn = (target.get("part_number") or "").strip()
    old_pn = (((old_device or {}).get("mcu") or {}).get("part_number") or "").strip()

    if not target_pn or not old_pn:
        missing = "目标型号" if not target_pn else "旧硬件型号"
        return {"verdict": PENDING,
                "summary": f"{missing}缺失，无法比对",
                "detail": [f"目标={target_pn or '<空>'}  实际={old_pn or '<空>'}"],
                "reasons": [f"{missing}未填写"]}

    detail = [f"目标型号 = {target_pn}", f"工程实际 = {old_pn}"]
    if target_pn.upper() != old_pn.upper():
        return {"verdict": FAIL,
                "summary": "型号错配，阻断",
                "detail": detail,
                "reasons": [f"{old_pn} ≠ {target_pn}：数据源还停在旧芯片，后续计算无意义"]}

    if not target.get("verified"):
        return {"verdict": PENDING,
                "summary": "型号一致，但未经手册核实",
                "detail": detail,
                "reasons": ["target_mcu_model.verified=false"]}

    return {"verdict": PASS, "summary": "型号一致且已核实", "detail": detail, "reasons": []}


# ---------------------------------------------------------------- 汇总

def run(constraints_path: Path, old_path: Path | None,
        elf_path: Path | None, device_path: Path) -> dict:
    constraints = json.loads(constraints_path.read_text(encoding="utf-8"))
    device = json.loads(device_path.read_text(encoding="utf-8"))

    stages = []

    # 1. 型号
    if old_path and old_path.is_file():
        old_device = json.loads(old_path.read_text(encoding="utf-8"))
        m = check_model(constraints, old_device)
        stages.append({"stage": "型号一致性", **m})
    else:
        stages.append({"stage": "型号一致性", "verdict": PENDING,
                       "summary": "没有旧硬件描述文件",
                       "detail": [], "reasons": [f"未提供或不存在：{old_path or '（未提供）'}"]})

    # 前置阻断：型号错配说明数据源还停在旧芯片，后面的计算全是无效分析，直接跳过。
    if stages[-1]["verdict"] == FAIL:
        for name in ("时钟与 CAN 位时序", "固件体积"):
            stages.append({"stage": name, "verdict": PENDING, "skipped": True,
                           "summary": "前置型号校验失败，未执行",
                           "detail": [], "reasons": []})
        return {
            "verdict": FAIL,
            "constraints": str(constraints_path),
            "old_device": str(old_path) if old_path else None,
            "elf": str(elf_path) if elf_path else None,
            "device_file": str(device_path),
            "stages": stages,
        }

    # 2. 时钟
    c = clock_mod.evaluate(constraints, device)
    stages.append({
        "stage": "时钟与 CAN 位时序",
        "verdict": c["verdict"],
        "summary": _clock_summary(c),
        "detail": [f"{x['name']}：{x['detail']}" for x in c.get("checks", [])],
        "reasons": c.get("reasons", []),
    })

    # 3. 体积
    if elf_path and elf_path.is_file():
        s = size_mod.evaluate(elf_path, device, constraints)
        comp = s.get("computed") or {}
        det = []
        if comp:
            det.append(f"Flash 已用 {comp['flash']['used_bytes']} B / 容量 {comp['flash']['capacity_bytes']} B")
            det.append(f"RAM   已用 {comp['ram']['used_bytes']} B / 容量 {comp['ram']['capacity_bytes']} B")
        stages.append({
            "stage": "固件体积",
            "verdict": s["verdict"],
            "summary": "已测量" if comp else "无法测量",
            "detail": det,
            "reasons": s.get("reasons", []) + s.get("warnings", []),
        })
    else:
        stages.append({"stage": "固件体积", "verdict": PENDING,
                       "summary": "没有可测量的 ELF",
                       "detail": [], "reasons": [f"未提供或不存在：{elf_path}"]})

    # 总判决：只统计真正执行过的环节
    active = [s for s in stages if not s.get("skipped")]
    worst = max((s["verdict"] for s in active), key=lambda v: RANK[v])
    return {
        "verdict": worst,
        "constraints": str(constraints_path),
        "old_device": str(old_path) if old_path else None,
        "elf": str(elf_path) if elf_path else None,
        "device_file": str(device_path),
        "stages": stages,
    }


def _clock_summary(c: dict) -> str:
    comp = c.get("computed") or {}
    if not comp:
        return "无法计算"
    mhz = lambda hz: f"{hz / 1_000_000:.1f}MHz"
    return (f"SYSCLK {mhz(comp['sysclk_hz'])} / "
            f"PCLK1 {mhz(comp['pclk1_hz'])} / PCLK2 {mhz(comp['pclk2_hz'])}")


# ---------------------------------------------------------------- 输出

def render(report: dict) -> str:
    L = []
    L.append("=" * 58)
    L.append(f"  总判决：{report['verdict']}")
    L.append("=" * 58)
    for s in report["stages"]:
        L.append("")
        tag = "跳过" if s.get("skipped") else s["verdict"]
        L.append(f"[{tag}] {s['stage']} —— {s['summary']}")
        for d in s.get("detail", []):
            L.append(f"    {d}")
        for r in s.get("reasons", []):
            L.append(f"    · {r}")
    L.append("")
    L.append("-" * 58)
    L.append("输入：" + report["constraints"])
    L.append("      " + (report["old_device"] or "（未提供）"))
    L.append("      " + (report["elf"] or "（未提供）"))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="迁移门禁总控：型号 + 时钟 + 体积 → 一个总判决")
    ap.add_argument("--constraints", default=str(REPO / "constraints.json"))
    ap.add_argument("--old", default=None, help="改版前的硬件描述 JSON")
    ap.add_argument("--elf", default=None, help="编译产物 ELF")
    ap.add_argument("--device", default=str(REPO / "devices" / "stm32f407vgt6.json"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    report = run(Path(args.constraints),
                 Path(args.old) if args.old else None,
                 Path(args.elf) if args.elf else None,
                 Path(args.device))

    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
