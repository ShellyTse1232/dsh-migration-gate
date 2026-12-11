#!/usr/bin/env python3
"""gate —— 把六道判据串成一条流水线，出一个总判决。

判据顺序：型号一致性 → 旧板事实来源 → 引脚占用与复用 → 固件适配性 →
时钟与 CAN 位时序 → 固件体积。缺输入的一律 PENDING，不允许降级为 PASS。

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
import fw_pins as fw_pins_mod
import fw_size as size_mod
import pin_check as pin_mod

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


# ---------------------------------------------------------------- 旧板事实来源

def check_old_source(constraints: dict, old_device: dict | None) -> dict:
    """旧板事实的新鲜度：约束声明的是哪次快照，文件里是不是同一次。"""
    decl = constraints.get("old_source") or {}
    prov = (old_device or {}).get("_provenance") or {}

    if not decl:
        return {"verdict": PENDING, "summary": "未声明旧板事实的来源快照",
                "detail": [], "reasons": ["constraints.old_source 缺失：无法判断旧板事实是否过期"]}
    if not prov:
        return {"verdict": PENDING, "summary": "旧硬件描述缺少来源信息",
                "detail": [], "reasons": ["old_device._provenance 缺失"]}

    kind = prov.get("kind")
    want = decl.get("kind")
    detail = [f"约束声明：{want or '<空>'}",
              f"文件实际：{kind or '<空>'}"]
    if not kind:
        return {"verdict": PENDING, "summary": "旧硬件描述未声明来源类型",
                "detail": detail, "reasons": ["old_device._provenance.kind 缺失"]}
    if kind != want:
        return {"verdict": FAIL, "summary": "旧板事实来源类型不一致",
                "detail": detail,
                "reasons": [f"约束按 {want} 引用，文件却是 {kind}"]}

    if kind == "synthetic":
        return {"verdict": PASS, "summary": "已显式声明为合成件，新鲜度不适用",
                "detail": detail, "reasons": []}

    if kind == "project":
        a = (decl.get("enet_sha256") or "").strip()
        b = (prov.get("enet_sha256") or "").strip()
        detail.append(f"声明摘要：{a[:12] or '<空>'}…  文件摘要：{b[:12] or '<空>'}…")
        if not a or not b:
            return {"verdict": PENDING, "summary": "缺少工程快照摘要，无法判断新鲜度",
                    "detail": detail, "reasons": ["enet_sha256 缺失"]}
        if a != b:
            return {"verdict": FAIL, "summary": "旧板事实与声明的工程快照不一致",
                    "detail": detail,
                    "reasons": ["sha256 不同：旧板事实可能过期，或导出的是另一版工程"]}
        return {"verdict": PASS, "summary": "与声明的工程快照一致",
                "detail": detail, "reasons": []}

    return {"verdict": PENDING, "summary": f"未知的来源类型：{kind}",
            "detail": detail, "reasons": ["只认识 synthetic / project"]}


# ---------------------------------------------------------------- 引脚占用与复用

PIN_DATA_BY_FAMILY = {
    "STM32F407": REPO / "devices" / "evidence" / "STM32F407VGTx.pin-data.xml",
}


def _pin_capability_data(device: dict):
    name = (device.get("device") or "").upper()
    for family, path in PIN_DATA_BY_FAMILY.items():
        if name.startswith(family) and path.is_file():
            return pin_mod.load_pin_data(path)
    return None


def check_pins(constraints: dict, device: dict) -> dict:
    """目标脚在旧板上是否已被占用；这颗片子能否把它复用成该信号。"""
    mapping = constraints.get("pins_mapping") or []
    if not mapping:
        return {"verdict": PENDING, "summary": "未声明引脚映射",
                "detail": [], "reasons": ["constraints.pins_mapping 为空"]}

    board = {p.get("name"): (p.get("net") or "")
             for p in (constraints.get("board_pins") or []) if p.get("name")}
    pin_data = _pin_capability_data(device)
    problems: list[str] = []
    pending: list[str] = []
    detail: list[str] = []
    seen: dict[str, str] = {}

    for item in mapping:
        sig = item.get("signal")
        pin = item.get("target_pin")
        if not sig or not pin:
            pending.append("引脚映射条目缺 signal/target_pin")
            continue
        if pin in seen:
            problems.append(f"{pin} 同时分配给 {seen[pin]} 与 {sig}")
            continue
        seen[pin] = sig

        if pin not in board:
            pending.append(f"旧板引脚表里没有 {pin}，无法判断它是否已被占用")
            continue
        old_net = (board.get(pin) or "").strip()
        expected = (item.get("board_net") or "").strip()
        if old_net and expected and old_net != expected:
            problems.append(f"{pin} 在旧板上接的是 {old_net}，本次要接 {sig}（期望网络 {expected}）")
        elif old_net and not expected:
            problems.append(f"{pin} 在旧板上已被 {old_net} 占用，约束没有声明它要换成什么")
        elif not old_net:
            pending.append(f"{pin} 在旧板上未连线：新板要不要补线，不在旧板事实里")

        if pin_data is None:
            pending.append(f"没有 {device.get('device')} 的官方引脚数据，无法核对 {sig}={pin}")
            continue
        cap = pin_mod.check(pin_data, sig, pin)
        if cap["ok"]:
            detail.append(f"{sig} = {pin}：{cap['reason']}")
        else:
            problems.append(cap["reason"])

    if problems:
        return {"verdict": FAIL, "summary": "引脚占用/复用不成立",
                "detail": detail, "reasons": problems}
    if pending:
        return {"verdict": PENDING, "summary": "引脚判据缺输入",
                "detail": detail, "reasons": pending}
    return {"verdict": PASS, "summary": "引脚占用与复用均成立",
            "detail": detail, "reasons": []}


# ---------------------------------------------------------------- 固件适配性

def check_firmware(constraints: dict, constraints_path: Path, device: dict) -> dict:
    """固件里真的把信号配到了约束声明的那颗脚上吗。"""
    fw = constraints.get("firmware") or {}
    rel = fw.get("pins")
    if not rel:
        return {"verdict": PENDING, "summary": "未声明固件引脚配置",
                "detail": [], "reasons": ["constraints.firmware.pins 为空"]}

    path = Path(rel)
    if not path.is_absolute():
        path = (constraints_path.parent / path).resolve()
    if not path.is_file():
        return {"verdict": PENDING, "summary": "固件引脚配置不存在",
                "detail": [], "reasons": [str(path)]}
    try:
        info = fw_pins_mod.extract(path)
    except Exception as exc:  # 解析失败是缺输入，不是证伪
        return {"verdict": PENDING, "summary": "固件引脚配置无法解析",
                "detail": [], "reasons": [str(exc)]}
    if not info["pins"]:
        return {"verdict": PENDING, "summary": "固件里没有可识别的引脚配置",
                "detail": [], "reasons": [str(path)]}

    mapping = constraints.get("pins_mapping") or []
    target = ((constraints.get("target_mcu_model") or {}).get("part_number") or "").strip()
    problems: list[str] = []
    detail: list[str] = []

    fw_mcu = info.get("mcu")
    if fw_mcu and target:
        if fw_pins_mod.normalize_mcu(fw_mcu) != fw_pins_mod.normalize_mcu(target):
            problems.append(f"固件编译目标是 {fw_mcu}，约束目标是 {target}")

    for item in mapping:
        sig = item.get("signal")
        pin = item.get("target_pin")
        if not sig or not pin:
            continue
        canon = pin_mod.normalize(sig)
        fw_pin = info["signals"].get(canon)
        if fw_pin is None:
            problems.append(f"固件里没有把 {sig} 配到任何引脚，约束却声明它在 {pin}")
            continue
        if fw_pin != pin:
            problems.append(f"固件把 {sig} 配在 {fw_pin}，约束声明在 {pin}")
        else:
            detail.append(f"{sig} = {pin}：固件一致")
        other = info["pins"].get(pin)
        if other and pin_mod.normalize(other) != canon:
            problems.append(f"固件把 {pin} 配成 {other}，与约束的 {sig} 冲突")

    if problems:
        return {"verdict": FAIL, "summary": "固件与约束不一致",
                "detail": detail, "reasons": problems}
    if not mapping:
        return {"verdict": PENDING, "summary": "约束没有引脚映射，固件无从对照",
                "detail": detail, "reasons": []}
    return {"verdict": PASS, "summary": "固件引脚配置与约束一致",
            "detail": detail, "reasons": []}


# ---------------------------------------------------------------- 汇总

def run(constraints_path: Path, old_path: Path | None,
        elf_path: Path | None, device_path: Path) -> dict:
    constraints = json.loads(constraints_path.read_text(encoding="utf-8"))
    device = json.loads(device_path.read_text(encoding="utf-8"))

    stages = []

    # 1. 型号
    old_device = None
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
        for name in ("旧板事实来源", "引脚占用与复用", "固件适配性", "时钟与 CAN 位时序", "固件体积"):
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

    # 2. 旧板事实来源
    stages.append({"stage": "旧板事实来源", **check_old_source(constraints, old_device)})

    # 3. 引脚占用与复用
    stages.append({"stage": "引脚占用与复用", **check_pins(constraints, device)})

    # 4. 固件适配性
    stages.append({"stage": "固件适配性",
                   **check_firmware(constraints, constraints_path, device)})

    # 5. 时钟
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
    ap = argparse.ArgumentParser(description="软硬件约束迁移门禁总控：六道判据 → 一个总判决")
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
