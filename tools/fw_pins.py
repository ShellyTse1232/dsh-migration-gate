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
    info = parse_ioc(text) if path.suffix.lower() == ".ioc" else parse_c(text)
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
