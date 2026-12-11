#!/usr/bin/env python3
"""fw_pins -- 从固件工程里读出它实际配置了哪些「信号 <-> 引脚」。

为什么需要它
------------
约束文件说「CAN1 走 PB8/PB9」只是一句声明。固件里到底配没配、配在哪，
是另一个可检验的事实。这个工具只负责把固件说的事实提取成 JSON；
判据在 gate.py（缺输入 -> PENDING，不一致 -> FAIL）。

支持两种输入
------------
* CubeMX .ioc：读 P<port><n>.Signal=<SIGNAL> 与 Mcu.CPN=...
* 本仓库示例固件的 C 引脚表：形如 {"CAN1_TX", "PB9", 9} 的初始化项，
  以及 #define TARGET_MCU "STM32F407VGT6"。

提取不到就报错，不猜。

用法：
    python tools/fw_pins.py --firmware path/to/1.ioc
    python tools/fw_pins.py --firmware examples/f407_minimal/main.c --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pin_check as pin_mod

#: 订货码后缀不是器件型号的一部分：VET6TR 与 VET6 是同一颗，TR 是编带。
_MCU_SUFFIX_RE = re.compile(r"^(STM32[A-Z0-9]+?)(TRx|TR|Tx|T|U)$", re.I)

#: PB8.Signal=CAN1_RX；PA0-WKUP 这类带功能后缀的写法要截回 PA0。
_IOC_SIGNAL_RE = re.compile(r"^(P[A-Z]\d+)(?:-[A-Z0-9_]+)?\.Signal=(\S+)\s*$")

#: C 引脚表：{"CAN1_TX", "PB9", 9}
_C_TABLE_RE = re.compile(r'\{\s*"([A-Za-z0-9_+\-]+)"\s*,\s*"(P[A-Z]\d{1,2})"\s*,\s*\d+\s*\}')

#: #define TARGET_MCU "STM32F407VGT6"
_C_MCU_RE = re.compile(r'#define\s+TARGET_MCU\s+"([^"]+)"')

#: CAN_BS1_3TQ / CAN_SJW_1TQ -> 数字
_TQ_RE = re.compile(r"CAN_(?:BS\d|SJW)_(\d+)TQ")

#: RCC_HCLK_DIV4 -> 4
_DIV_RE = re.compile(r"RCC_HCLK_DIV(\d+)")

#: C 固件里的 PLL 寄存器整段赋值：RCC_PLLCFGR = (8UL << 0) | ... ;
_C_PLLCFGR_RE = re.compile(r"RCC_PLLCFGR\s*=\s*([^;]+);", re.S)

#: 位段写法 (值 << 偏移)；UL/U/L 后缀可有可无
_C_SHIFT_TERM_RE = re.compile(r"\(\s*(0x[0-9A-Fa-f]+|\d+)\s*(?:UL|U|L)?\s*<<\s*(\d+)\s*\)")

#: 总线分频是分两行写的：cfgr &= ~(...); cfgr |= (5UL << 10);
_C_CFGR_OR_RE = re.compile(r"cfgr\s*\|=\s*\(\s*(0x[0-9A-Fa-f]+|\d+)\s*(?:UL|U|L)?\s*<<\s*(\d+)\s*\)")

#: RCC_CFGR 的 HPRE / PPRE 编码（值 -> 分频系数）
_HPRE = {0: 1, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1, 7: 1,
         8: 2, 9: 4, 10: 8, 11: 16, 12: 64, 13: 128, 14: 256, 15: 512}
_PPRE = {0: 1, 1: 1, 2: 1, 3: 1, 4: 2, 5: 4, 6: 8, 7: 16}


def _unescape(text: str) -> str:
    """CubeMX 的转义：空格写作 `\\ `，冒号写作 `\\:`。"""
    return text.replace("\\ ", " ").replace("\\:", ":").strip()


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _tq(value):
    """CAN_BS1_3TQ -> 3。"""
    if value is None:
        return None
    m = _TQ_RE.search(str(value))
    return int(m.group(1)) if m else _int(value)


def _div(value):
    """RCC_HCLK_DIV4 -> 4。"""
    if value is None:
        return None
    m = _DIV_RE.search(str(value))
    return int(m.group(1)) if m else _int(value)


def _ioc_pairs(text: str) -> dict:
    """把 .ioc 解析成 {前缀: {键: 已去转义的值}}，例如 pairs['RCC']['PLLM']。"""
    out: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        if "." not in key:
            continue
        prefix, name = key.split(".", 1)
        out.setdefault(prefix, {})[name] = _unescape(value)
    return out


def _exact_div(a, b):
    """a / b 且能整除时返回整数，否则 None。"""
    if not a or not b or a % b:
        return None
    return a // b


def _clock_from_ioc(rcc: dict) -> dict:
    """从 RCC.* 读时钟配置；PLLP 不在 .ioc 里时由 VCO/PLLCLK 反推。"""
    hse = _int(rcc.get("HSE_VALUE"))
    m, n, q = _int(rcc.get("PLLM")), _int(rcc.get("PLLN")), _int(rcc.get("PLLQ"))
    sysclk = _int(rcc.get("SYSCLKFreq_VALUE"))
    hclk = _int(rcc.get("AHBFreq_Value"))
    pclk1, pclk2 = _int(rcc.get("APB1Freq_Value")), _int(rcc.get("APB2Freq_Value"))
    vco_in, vco_out = _int(rcc.get("VCOInputFreq_Value")), _int(rcc.get("VCOOutputFreq_Value"))
    pllclk = _int(rcc.get("PLLCLKFreq_Value"))
    pll48 = _int(rcc.get("PLLQCLKFreq_Value")) or _int(rcc.get("48MHZClocksFreq_Value"))

    p = _int(rcc.get("PLLP"))
    if p is None:
        p = _exact_div(vco_out, pllclk)          # 336M / 168M = 2

    ahb = _div(rcc.get("HCLKDivider")) or _exact_div(sysclk, hclk)
    apb1 = _div(rcc.get("APB1CLKDivider")) or _exact_div(hclk, pclk1)
    apb2 = _div(rcc.get("APB2CLKDivider")) or _exact_div(hclk, pclk2)

    return {
        "source": "ioc",
        "hse_hz": hse,
        "pll": {"m": m, "n": n, "p": p, "q": q},
        "sysclk_hz": sysclk,
        "hclk_hz": hclk,
        "pclk1_hz": pclk1,
        "pclk2_hz": pclk2,
        "vco_in_hz": vco_in,
        "vco_out_hz": vco_out,
        "pll48_hz": pll48,
        "ahb_prescaler": ahb,
        "apb1_prescaler": apb1,
        "apb2_prescaler": apb2,
        "sysclk_source": rcc.get("SYSCLKSource"),
        "derived": {"p": "VCOOutput/PLLCLK" if _int(rcc.get("PLLP")) is None and p else None},
    }


def _can_from_ioc(pairs: dict) -> dict:
    """CAN1.* / CAN2.* -> {实例: {prescaler, bs1_tq, bs2_tq, sjw_tq, baudrate_bps}}。"""
    out = {}
    for inst in ("CAN1", "CAN2"):
        section = pairs.get(inst) or {}
        if not section:
            continue
        item = {
            "prescaler": _int(section.get("Prescaler")),
            "bs1_tq": _tq(section.get("BS1")),
            "bs2_tq": _tq(section.get("BS2")),
            "sjw_tq": _tq(section.get("SJW")),
            "baudrate_bps": _int(section.get("CalculateBaudRate")),
        }
        if any(v is not None for v in item.values()):
            out[inst] = item
    return out


def _or_terms(expr: str) -> int:
    """把 `(8UL << 0) | (336UL << 6) | ...` 求值成 32 位整数。"""
    value = 0
    for num, shift in _C_SHIFT_TERM_RE.findall(expr):
        value |= int(num, 0) << int(shift)
    return value


def _clock_from_c(text: str):
    """从 C 固件的 RCC_PLLCFGR 赋值与 cfgr 位段写入里读出 PLL 与总线分频。"""
    m = _C_PLLCFGR_RE.search(text)
    if not m:
        return None
    value = _or_terms(m.group(1))
    mm, nn = value & 0x3F, (value >> 6) & 0x1FF
    if not mm or not nn:
        return None
    pp = 2 * (((value >> 16) & 0x3) + 1)      # 00->2 01->4 10->6 11->8
    qq = (value >> 24) & 0xF

    clock = {
        "source": "c",
        "hse_hz": None,                        # 板级事实，C 固件不声明
        "pll": {"m": mm, "n": nn, "p": pp, "q": qq},
        "sysclk_hz": None, "hclk_hz": None, "pclk1_hz": None, "pclk2_hz": None,
        "vco_in_hz": None, "vco_out_hz": None, "pll48_hz": None,
        "ahb_prescaler": None, "apb1_prescaler": None, "apb2_prescaler": None,
        "sysclk_source": None,
    }
    written = {int(shift): int(num, 0) for num, shift in _C_CFGR_OR_RE.findall(text)}
    if 4 in written:
        clock["ahb_prescaler"] = _HPRE.get(written[4])
    if 10 in written:
        clock["apb1_prescaler"] = _PPRE.get(written[10])
    if 13 in written:
        clock["apb2_prescaler"] = _PPRE.get(written[13])
    return clock


def normalize_mcu(name):
    """把 VET6TR / VET6 归一到同一颗；不认识的后缀原样保留。"""
    if not name:
        return None
    text = name.strip().upper()
    m = _MCU_SUFFIX_RE.match(text)
    return m.group(1) if m else text


def parse_ioc(text):
    pins = {}
    mcu = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Mcu.CPN="):
            mcu = line.split("=", 1)[1].strip() or None
            continue
        m = _IOC_SIGNAL_RE.match(line)
        if m:
            pins[m.group(1)] = m.group(2)
    return {"format": "ioc", "mcu": mcu, "pins": pins}


def parse_c(text):
    pins = {}
    for m in _C_TABLE_RE.finditer(text):
        pins[m.group(2)] = m.group(1)
    mcu_m = _C_MCU_RE.search(text)
    return {"format": "c", "mcu": mcu_m.group(1) if mcu_m else None, "pins": pins}


def extract(path):
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".ioc":
        info = parse_ioc(text)
        pairs = _ioc_pairs(text)
        info["clock"] = _clock_from_ioc(pairs.get("RCC") or {})
        info["can"] = _can_from_ioc(pairs)
    else:
        info = parse_c(text)
        info["clock"] = _clock_from_c(text)
        info["can"] = {}
    info["source"] = str(path)
    info["pins"] = dict(sorted(info["pins"].items()))
    info["signals"] = {pin_mod.normalize(sig): pin for pin, sig in info["pins"].items()}
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description="从固件工程提取引脚配置")
    ap.add_argument("--firmware", required=True, help=".ioc 或含引脚表的 C 文件")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    path = Path(args.firmware)
    if not path.is_file():
        print(f"固件文件不存在：{path}", file=sys.stderr)
        return 1
    info = extract(path)
    if not info["pins"]:
        print(f"没有从 {path} 提取到任何引脚配置", file=sys.stderr)
        return 2

    payload = json.dumps(info, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8", newline="\n")
        print(f"已写入 {args.out}")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
