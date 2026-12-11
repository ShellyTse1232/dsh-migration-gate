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
import re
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


def check_pins(constraints: dict, device: dict, board_facts: list | None = None) -> dict:
    """目标脚在旧板上是否已被占用；这颗片子能否把它复用成该信号。

    给了新板事实（--new）时以新板为准：迁移后要判的是「新板上这个脚接什么」，
    旧板只用来判断「这次改动有没有被声明」（见 check_board_change）。
    """
    mapping = constraints.get("pins_mapping") or []
    if not mapping:
        return {"verdict": PENDING, "summary": "未声明引脚映射",
                "detail": [], "reasons": ["constraints.pins_mapping 为空"]}

    if board_facts is None:
        board_facts = constraints.get("board_pins") or []
    board = {p.get("name"): (p.get("net") or "")
             for p in board_facts if p.get("name")}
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
            pending.append(f"板级事实里没有 {pin}，无法判断它是否已被占用")
            continue
        old_net = (board.get(pin) or "").strip()
        expected = (item.get("board_net") or "").strip()
        if old_net and expected and old_net != expected:
            problems.append(f"{pin} 在板级事实里接的是 {old_net}，本次要接 {sig}（期望网络 {expected}）")
        elif old_net and not expected:
            problems.append(f"{pin} 已被 {old_net} 占用，约束没有声明它要换成什么")
        elif not old_net:
            pending.append(f"{pin} 在板级事实里未连线：要不要补线，不在已有事实里")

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

def _declares_clock(c: dict) -> bool:
    pll = c.get("pll") or {}
    return any([c.get("hse_hz"), c.get("sysclk_hz"), pll.get("m"), pll.get("n"),
                c.get("ahb_prescaler"), c.get("apb1_prescaler"), c.get("apb2_prescaler")])


def _compare_clock(fw_clock: dict | None, c: dict,
                   problems: list[str], detail: list[str], pending: list[str]) -> None:
    """约束里的时钟目标 vs 固件里声明的时钟配置（三方对账的第一、二方）。"""
    if not _declares_clock(c):
        if fw_clock and (fw_clock.get("pll") or {}).get("m"):
            detail.append("提示：约束未声明时钟目标，固件时钟配置未比对")
        return
    if not fw_clock or not (fw_clock.get("pll") or {}).get("m"):
        pending.append("约束声明了时钟目标，但固件里抽不到时钟配置"
                       "（.ioc 的 RCC.* / C 的 RCC_PLLCFGR 赋值）")
        return

    pll, req = fw_clock.get("pll") or {}, c.get("pll") or {}
    pairs = [
        ("HSE", fw_clock.get("hse_hz"), c.get("hse_hz"), " Hz"),
        ("PLL_M", pll.get("m"), req.get("m"), ""),
        ("PLL_N", pll.get("n"), req.get("n"), ""),
        ("PLL_P", pll.get("p"), req.get("p"), ""),
        ("PLL_Q", pll.get("q"), req.get("q"), ""),
        ("AHB 分频", fw_clock.get("ahb_prescaler"), c.get("ahb_prescaler"), ""),
        ("APB1 分频", fw_clock.get("apb1_prescaler"), c.get("apb1_prescaler"), ""),
        ("APB2 分频", fw_clock.get("apb2_prescaler"), c.get("apb2_prescaler"), ""),
    ]
    for label, got, want, unit in pairs:
        if got is None or want is None:
            continue
        if int(got) != int(want):
            problems.append(f"{label}：固件 {got}{unit} ≠ 约束 {want}{unit}")
        else:
            detail.append(f"{label}：固件 {got}{unit} 与约束一致")

    # .ioc 里的派生频率必须能被 HSE/M/N/P 复算出来，否则是配置过期或自相矛盾。
    if fw_clock.get("source") == "ioc" and fw_clock.get("hse_hz") \
            and pll.get("m") and pll.get("n") and pll.get("p"):
        hse, m, n, p = int(fw_clock["hse_hz"]), int(pll["m"]), int(pll["n"]), int(pll["p"])
        if hse % m:
            problems.append(f".ioc 自相矛盾：HSE {hse} Hz 不能被 PLLM {m} 整除")
            return
        vco_in = hse // m
        vco_out = vco_in * n
        sysclk = vco_out // p if vco_out % p == 0 else None
        checks = [
            ("VCOInputFreq_Value", fw_clock.get("vco_in_hz"), vco_in),
            ("VCOOutputFreq_Value", fw_clock.get("vco_out_hz"), vco_out),
            ("SYSCLKFreq_VALUE", fw_clock.get("sysclk_hz"), sysclk),
        ]
        ahb = fw_clock.get("ahb_prescaler")
        if sysclk and ahb:
            hclk = sysclk // int(ahb)
            checks.append(("AHBFreq_Value", fw_clock.get("hclk_hz"), hclk))
            if fw_clock.get("apb1_prescaler"):
                checks.append(("APB1Freq_Value", fw_clock.get("pclk1_hz"),
                               hclk // int(fw_clock["apb1_prescaler"])))
            if fw_clock.get("apb2_prescaler"):
                checks.append(("APB2Freq_Value", fw_clock.get("pclk2_hz"),
                               hclk // int(fw_clock["apb2_prescaler"])))
        if pll.get("q"):
            checks.append(("PLLQCLKFreq_Value", fw_clock.get("pll48_hz"),
                           vco_out // int(pll["q"])))
        for label, declared, computed in checks:
            if declared is None or computed is None:
                continue
            if int(declared) != int(computed):
                problems.append(f".ioc 自相矛盾：{label} 声明 {declared} Hz，"
                                f"按 HSE/M/N/P 复算是 {computed} Hz")
            else:
                detail.append(f".ioc 自洽：{label} = {computed} Hz")


def _compare_can(fw_clock: dict | None, fw_can: dict | None, c: dict,
                 problems: list[str], detail: list[str], pending: list[str]) -> None:
    """固件里声明的 CAN 位时序 vs 约束里的 CAN 目标。"""
    req = c.get("can_bit_timing") or {}
    baud = req.get("baudrate_bps")
    if not baud:
        if fw_can:
            detail.append("提示：固件声明了 CAN 配置，但约束未声明 CAN 波特率")
        return
    if not fw_can:
        detail.append("提示：固件未声明 CAN 配置，波特率未比对（不作为匹配证据）")
        return

    inst = "CAN1" if "CAN1" in fw_can else next(iter(fw_can))
    got = fw_can[inst]
    psc, bs1, bs2 = got.get("prescaler"), got.get("bs1_tq"), got.get("bs2_tq")
    if None in (psc, bs1, bs2):
        pending.append(f"固件 {inst} 配置不完整（prescaler/BS1/BS2 有缺），无法复算波特率")
        return
    f_can = (fw_clock or {}).get("pclk1_hz")
    if not f_can:
        pending.append("固件声明了 CAN 配置，但抽不到 APB1 时钟，无法复算波特率")
        return

    total_tq = 1 + int(bs1) + int(bs2)
    actual = int(f_can) / (int(psc) * total_tq)
    if abs(actual - int(baud)) > 1.0:
        problems.append(f"CAN 波特率：固件 {actual:.0f} bps ≠ 约束 {baud} bps"
                        f"（prescaler={psc} BS1={bs1} BS2={bs2} @ {int(f_can)} Hz）")
    else:
        detail.append(f"CAN 波特率：固件 {actual:.0f} bps 与约束一致")

    declared = got.get("baudrate_bps")
    if declared and abs(actual - int(declared)) > 1.0:
        problems.append(f"固件自相矛盾：按 prescaler/BS1/BS2 复算 {actual:.0f} bps，"
                        f"但 .ioc 声明 {declared} bps")

    sample = (1 + int(bs1)) / total_tq * 100.0
    target = req.get("sample_point_pct")
    if target is None:
        detail.append(f"提示：固件采样点 {sample:.2f}%"
                      "（约束未设目标；87.5% 是惯例，不是硬限）")
    elif abs(sample - float(target)) > 2.5:
        problems.append(f"CAN 采样点：固件 {sample:.2f}% 偏离约束目标 {target}%"
                        "（容差 2.5 个百分点）")
    else:
        detail.append(f"CAN 采样点：固件 {sample:.2f}% 在约束目标 {target}% 的容差内")


def check_firmware(constraints: dict, constraints_path: Path, device: dict) -> dict:
    """固件声明的引脚、时钟、CAN 是否与约束一致。

    引脚是必要面；时钟是必要面（约束声明了就必须能在固件里看到）；
    CAN 只在固件真的声明了 CAN 配置时才硬比对——没启用 CAN 不等于不匹配，
    但报告里要写明「未比对」，不能当成匹配证据。
    """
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
    pending: list[str] = []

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

    clock_req = constraints.get("clock_requirements") or {}
    _compare_clock(info.get("clock"), clock_req, problems, detail, pending)
    _compare_can(info.get("clock"), info.get("can"), clock_req, problems, detail, pending)

    if problems:
        return {"verdict": FAIL, "summary": "固件与约束不一致",
                "detail": detail, "reasons": problems}
    if pending:
        return {"verdict": PENDING, "summary": "固件侧缺输入，无法判定",
                "detail": detail, "reasons": pending}
    if not mapping:
        return {"verdict": PENDING, "summary": "约束没有引脚映射，固件无从对照",
                "detail": detail, "reasons": []}
    return {"verdict": PASS, "summary": "固件引脚、时钟与 CAN 配置均与约束一致",
            "detail": detail, "reasons": []}


# ---------------------------------------------------------------- 旧板 → 新板

_PIN_NAME_RE = re.compile(r"^(P[A-K]\d+)")


def _pin_name(name) -> str:
    text = str(name or "").strip().upper()
    m = _PIN_NAME_RE.match(text)
    return m.group(1) if m else text


def _board_map(pins: list | None) -> dict:
    """把 [{name, net}] 变成 {规范引脚名: 网络}；同名只留第一条（网表可能有重复符号脚）。"""
    out: dict[str, str] = {}
    for p in pins or []:
        name = _pin_name(p.get("name"))
        if not name or name in out:
            continue
        out[name] = (p.get("net") or "").strip()
    return out


def check_board_change(constraints: dict, old_device: dict | None, new_board: dict | None) -> dict:
    """旧板 → 新板：板级连接变了没有；变了的是不是都声明了；新板网络与声明是否一致。"""
    if not new_board:
        return {"verdict": PENDING, "summary": "没有新板事实",
                "detail": [], "reasons": ["未提供 --new，或文件不存在/无法解析"]}

    prov = new_board.get("_provenance") or {}
    kind = prov.get("kind")
    if not kind:
        return {"verdict": PENDING, "summary": "新板事实未声明来源",
                "detail": [],
                "reasons": ["new_board._provenance.kind 缺失（project / synthetic）"]}

    decl = constraints.get("new_source") or {}
    detail: list[str] = []
    if decl.get("kind") and decl["kind"] != kind:
        return {"verdict": FAIL, "summary": "新板事实来源类型与声明不一致",
                "detail": [f"约束声明：{decl['kind']}", f"文件实际：{kind}"],
                "reasons": [f"约束按 {decl['kind']} 引用，文件却是 {kind}"]}
    if kind == "project":
        want = (decl.get("enet_sha256") or "").strip()
        got = (prov.get("enet_sha256") or "").strip()
        detail += [f"声明摘要：{want[:12] or '<空>'}…", f"文件摘要：{got[:12] or '<空>'}…"]
        if decl and (not want or not got):
            return {"verdict": PENDING, "summary": "缺少工程快照摘要，无法确认新板事实",
                    "detail": detail, "reasons": ["new_source.enet_sha256 缺失"]}
        if decl and want != got:
            return {"verdict": FAIL, "summary": "新板事实与声明的工程快照不一致",
                    "detail": detail,
                    "reasons": ["sha256 不同：新板事实可能过期，或导出的是另一版工程"]}
    elif kind == "synthetic":
        detail.append("新板事实声明为 synthetic：结论只对这份合成事实成立")
    else:
        return {"verdict": PENDING, "summary": f"未知的新板来源类型：{kind}",
                "detail": detail, "reasons": ["只认识 project / synthetic"]}

    old = _board_map((old_device or {}).get("board_pins"))
    new = _board_map(new_board.get("board_pins"))
    if not old:
        return {"verdict": PENDING, "summary": "旧板缺少完整引脚表",
                "detail": detail,
                "reasons": ["old_device.board_pins 为空：网表 diff 需要完整旧板事实"
                            "（tools/enet_facts.py 生成）"]}
    if not new:
        return {"verdict": PENDING, "summary": "新板事实里没有引脚表",
                "detail": detail, "reasons": ["new_board.board_pins 为空"]}

    declared_target = {}
    declared_old = set()
    for item in constraints.get("pins_mapping") or []:
        pin = _pin_name(item.get("target_pin"))
        if pin:
            declared_target[pin] = item
        prev = _pin_name(item.get("previous_pin"))
        if prev:
            declared_old.add(prev)

    problems: list[str] = []
    changes: list[dict] = []
    for pin in sorted(set(old) | set(new)):
        a, b = old.get(pin), new.get(pin)
        if a == b:
            continue
        item = declared_target.get(pin)
        is_declared = item is not None or pin in declared_old
        changes.append({"pin": pin, "old_net": a or "", "new_net": b or "",
                        "declared": is_declared,
                        "change_kind": (item or {}).get("change_kind")})
        label = f"{pin}：{a or '<未连线>'} → {b or '<未连线>'}"
        if not is_declared:
            problems.append(f"{label}：板子改了，但 constraints.pins_mapping 没有声明这个变化")
        else:
            detail.append(f"{label}（已声明）")

    for pin, item in declared_target.items():
        if pin not in new:
            problems.append(f"{pin}：新板事实里没有这个脚")
            continue
        got = new.get(pin) or ""
        want = (item.get("board_net") or "").strip()
        if want and got != want:
            problems.append(f"{pin}：新板接的是 {got or '<未连线>'}，约束要求 {want}")
        elif want:
            detail.append(f"{pin}：新板网络 {got} 与约束一致")

    if problems:
        return {"verdict": FAIL, "summary": "旧板 → 新板的变化没有被约束覆盖",
                "detail": detail, "reasons": problems, "changes": changes}
    return {"verdict": PASS,
            "summary": "旧板 → 新板无变化" if not changes else "旧板 → 新板的变化均已声明",
            "detail": detail, "reasons": [], "changes": changes}


# ---------------------------------------------------------------- 汇总

def run(constraints_path: Path, old_path: Path | None,
        elf_path: Path | None, device_path: Path,
        new_path: Path | None = None) -> dict:
    constraints = json.loads(constraints_path.read_text(encoding="utf-8"))
    device = json.loads(device_path.read_text(encoding="utf-8"))

    new_board = None
    if new_path is not None and Path(new_path).is_file():
        try:
            new_board = json.loads(Path(new_path).read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            new_board = None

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
        skip = ["旧板事实来源"]
        if new_path is not None:
            skip.append("旧板→新板变化")
        skip += ["引脚占用与复用", "固件适配性", "时钟与 CAN 位时序", "固件体积"]
        for name in skip:
            stages.append({"stage": name, "verdict": PENDING, "skipped": True,
                           "summary": "前置型号校验失败，未执行",
                           "detail": [], "reasons": []})
        return {
            "verdict": FAIL,
            "constraints": str(constraints_path),
            "old_device": str(old_path) if old_path else None,
            "new_board": str(new_path) if new_path else None,
            "elf": str(elf_path) if elf_path else None,
            "device_file": str(device_path),
            "stages": stages,
            "migration": {"requested": new_path is not None, "verdict": PENDING,
                          "reason": "前置型号校验失败，迁移结论不成立"},
            "board_change": [],
        }

    # 2. 旧板事实来源
    stages.append({"stage": "旧板事实来源", **check_old_source(constraints, old_device)})

    # 3. 旧板 → 新板变化（只有给了新板事实才执行）
    board_change: list[dict] = []
    if new_board is not None:
        change = check_board_change(constraints, old_device, new_board)
        board_change = change.pop("changes", [])
        stages.append({"stage": "旧板→新板变化", **change})

    # 4. 引脚占用与复用：以最新已知的板级事实为准（给了新板就用新板）
    board_facts = (new_board.get("board_pins") or None) if new_board else None
    stages.append({"stage": "引脚占用与复用", **check_pins(constraints, device, board_facts)})

    # 5. 固件适配性
    stages.append({"stage": "固件适配性",
                   **check_firmware(constraints, constraints_path, device)})

    # 6. 时钟
    c = clock_mod.evaluate(constraints, device)
    stages.append({
        "stage": "时钟与 CAN 位时序",
        "verdict": c["verdict"],
        "summary": _clock_summary(c),
        "detail": [f"{x['name']}：{x['detail']}" for x in c.get("checks", [])],
        "reasons": c.get("reasons", []),
    })

    # 7. 体积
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

    if new_path is None:
        migration = {"requested": False, "verdict": PENDING,
                     "reason": "未提供新板网表（--new）：本次只校验约束方案，不构成迁移结论"}
    else:
        stage = next((s for s in stages if s["stage"] == "旧板→新板变化"), None)
        if stage is None:
            migration = {"requested": True, "verdict": PENDING,
                         "reason": f"新板网表无法读取：{new_path}"}
        else:
            migration = {"requested": True, "verdict": stage["verdict"],
                         "reason": stage["summary"]}

    return {
        "verdict": worst,
        "constraints": str(constraints_path),
        "old_device": str(old_path) if old_path else None,
        "new_board": str(new_path) if new_path else None,
        "elf": str(elf_path) if elf_path else None,
        "device_file": str(device_path),
        "stages": stages,
        "migration": migration,
        "board_change": board_change,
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

    changes = report.get("board_change") or []
    if changes:
        L.append("")
        L.append("旧板 → 新板变化：")
        for c in changes:
            tag = "已声明" if c.get("declared") else "未声明"
            kind = f"，{c['change_kind']}" if c.get("change_kind") else ""
            L.append(f"  {c['pin']}: {c['old_net'] or '<未连线>'} → "
                     f"{c['new_net'] or '<未连线>'}  [{tag}{kind}]")

    migration = report.get("migration") or {}
    if migration:
        L.append("")
        L.append(f"迁移结论：{migration['verdict']} —— {migration['reason']}")

    L.append("")
    L.append("-" * 58)
    L.append("输入：" + report["constraints"])
    L.append("      " + (report["old_device"] or "（未提供）"))
    L.append("      " + (report.get("new_board") or "（未提供）"))
    L.append("      " + (report["elf"] or "（未提供）"))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="软硬件约束迁移门禁总控：判据 → 一个总判决（提供 --new 时含旧板→新板变化）")
    ap.add_argument("--constraints", default=str(REPO / "constraints.json"))
    ap.add_argument("--old", default=None, help="改版前的硬件描述 JSON")
    ap.add_argument("--new", default=None, help="改版后的板级事实 JSON（tools/enet_facts.py 生成）")
    ap.add_argument("--elf", default=None, help="编译产物 ELF")
    ap.add_argument("--device", default=str(REPO / "devices" / "stm32f407vgt6.json"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    report = run(Path(args.constraints),
                 Path(args.old) if args.old else None,
                 Path(args.elf) if args.elf else None,
                 Path(args.device),
                 Path(args.new) if args.new else None)

    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
