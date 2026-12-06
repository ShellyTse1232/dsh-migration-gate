#!/usr/bin/env python3
"""pin_check —— 用 ST 官方开放引脚数据核对「信号 ↔ 引脚」是否成立。

为什么需要它：电路图只能告诉你某个引脚接到了哪根网络，不能告诉你这颗芯片的
这个引脚到底能不能当 CAN1_TX 用。那是芯片的复用能力，属于手册/官方数据。

数据源：STMicroelectronics/STM32_open_pin_data（BSD-3-Clause），
文件 mcu/STM32F407V(E-G)Tx.xml，随仓库固定在 devices/evidence/ 下，可复核。

用法：
    python tools/pin_check.py --data devices/evidence/STM32F407VGTx.pin-data.xml \
        --assign CAN1_TX=PB9 --assign CAN1_RX=PB8 --assign USB_DM=PA11

退出码：全部成立 0；有任一条不成立 1。
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: 本项目约束里的信号名 → ST 官方引脚数据（open pin data）里的信号名。
SIGNAL_ALIASES = {
    "USB_DM": "USB_OTG_FS_DM",
    "USB_DP": "USB_OTG_FS_DP",
    "USB_D-": "USB_OTG_FS_DM",
    "USB_D+": "USB_OTG_FS_DP",
}

#: 数据手册 Table 9 里的写法与 open pin data 不同，另一张别名表。
AF_SIGNAL_ALIASES = {
    "USB_DM": "OTG_FS_DM",
    "USB_DP": "OTG_FS_DP",
    "USB_D-": "OTG_FS_DM",
    "USB_D+": "OTG_FS_DP",
}


def load_af_map(path: Path) -> dict:
    """读数据手册 Table 9 的抽取结果（引脚 → {AF 编号: 功能名}）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _cell_matches(cell: str, wanted: str) -> str | None:
    """单元格可能写多个复用名（如 SPI2_NSS I2S2_WS）；PDF 抽取偶尔带前导下划线。"""
    for token in cell.replace("/", " ").split():
        cleaned = token.lstrip("_")
        if cleaned == wanted:
            return token
    return None


def find_af(af_map: dict, pin: str, signal: str) -> dict | None:
    """在数据手册的复用表里找「这个信号在这个引脚上是 AF 几」。找不到返回 None。"""
    wanted = AF_SIGNAL_ALIASES.get(signal, signal)
    entry = (af_map.get("pins") or {}).get(pin)
    if not entry:
        return None
    for af_no, cell in (entry.get("af") or {}).items():
        matched = _cell_matches(cell, wanted)
        if matched:
            return {"af": int(af_no), "cell": cell, "page": entry.get("page"),
                    "document": (af_map.get("source") or {}).get("document"),
                    "table": (af_map.get("source") or {}).get("table")}
    return None


def load_pin_data(path: Path) -> dict[str, set[str]]:
    """解析官方 MCU 描述：返回 {引脚名: {可用信号名}}。

    用 XML 解析器而不是正则：这份文件里既有成对的 <Pin>...</Pin>，也有自闭合的
    <Pin .../>（电源脚没有子元素）。正则会把自闭合标签当成开始标签，把后面若干个
    引脚吞进同一个 body —— PB8 就是这样丢的。
    """
    root = ET.parse(str(path)).getroot()
    pins: dict[str, set[str]] = {}
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag != "Pin":
            continue
        name = node.get("Name")
        if not name:
            continue
        signals = {s.get("Name") for s in node
                   if s.tag.rsplit("}", 1)[-1] == "Signal" and s.get("Name")}
        pins[name] = signals
    return pins


def normalize(signal: str) -> str:
    return SIGNAL_ALIASES.get(signal, signal)


def check(pin_data: dict[str, set[str]], signal: str, pin: str, limit: int = 8) -> dict:
    """核对一条「信号=引脚」。返回结构化结论，不抛异常。"""
    wanted = normalize(signal)
    if pin not in pin_data:
        return {
            "signal": signal, "pin": pin, "ok": False, "matched": None,
            "reason": f"官方数据里没有这个引脚：{pin}",
            "available": [],
        }
    available = sorted(pin_data[pin])
    if wanted in available:
        return {"signal": signal, "pin": pin, "ok": True, "matched": wanted,
                "reason": f"{pin} 在官方数据里支持 {wanted}", "available": available[:limit]}
    related = [s for s in available if s.split("_")[0] == wanted.split("_")[0]]
    reason = f"{pin} 不支持 {wanted}"
    if related:
        reason += f"；该引脚上的同类信号有：{', '.join(related)}"
    return {"signal": signal, "pin": pin, "ok": False, "matched": None,
            "reason": reason, "available": available[:limit]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用 ST 官方引脚数据核对信号与引脚的对应关系")
    ap.add_argument("--data", default=str(REPO / "devices" / "evidence" / "STM32F407VGTx.pin-data.xml"))
    ap.add_argument("--assign", action="append", default=[], metavar="SIGNAL=PIN")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    data_path = Path(args.data)
    if not data_path.is_file():
        print(f"引脚数据文件不存在：{data_path}", file=sys.stderr)
        return 1
    if not args.assign:
        ap.error("至少给一条 --assign SIGNAL=PIN")

    pin_data = load_pin_data(data_path)
    results = []
    for item in args.assign:
        if "=" not in item:
            print(f"--assign 需要 SIGNAL=PIN 形式：{item}", file=sys.stderr)
            return 1
        signal, pin = item.split("=", 1)
        results.append(check(pin_data, signal, pin))

    if args.json:
        print(json.dumps({"source": str(data_path), "results": results}, ensure_ascii=False, indent=2))
    else:
        print(f"引脚数据：{data_path}（{len(pin_data)} 个引脚）")
        for r in results:
            mark = "ok  " if r["ok"] else "×   "
            print(f"  {mark}{r['signal']} = {r['pin']}：{r['reason']}")

    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())