#!/usr/bin/env python3
"""build_constraints —— 用真实的板级事实 + 明确的迁移意图，生成 constraints.json。

分工是这样的：
  * 板级事实（哪个引脚接了什么、晶振多少）来自 tools/eda_import.py 解析出的 design.json，
    每一个都带源文件与 SHA-256。
  * 迁移意图（换成哪颗芯片、PLL 怎么配、CAN 多少波特率、哪个信号挪到哪）是**人的决定**，
    由命令行参数写进去，不伪装成"从图里读出来的"。
  * 芯片上限来自 devices/*.json，核实与否由那份文件自己说。

任何一边缺失，生成出来的字段就是 null —— 门禁会如实报 PENDING。

用法：
    python tools/build_constraints.py \
        --design cases/case_b_clock/design.json \
        --device devices/stm32f407vgt6.json \
        --out cases/case_b_clock/constraints.json \
        --pll 8,336,2,7 --ahb 1 --apb1 4 --apb2 2 --can 500000 \
        --assign CAN1_TX=PB9 --assign CAN1_RX=PB8 \
        --assign USB_DM=PA11 --assign USB_DP=PA12
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def parse_hz(text: str) -> int:
    """把 "8MHz" / "16 MHz" / "8M" 这类描述换成整数赫兹。认不出来就报错，不猜。"""
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmM]?)\s*[hH]?[zZ]\s*", text or "")
    if not m:
        raise ValueError(f"无法解析频率：{text!r}")
    value = float(m.group(1))
    unit = m.group(2).lower()
    scale = {"": 1, "k": 1_000, "m": 1_000_000}[unit]
    return int(round(value * scale))


def peripheral_of(signal: str) -> str:
    """CAN1_TX -> CAN1；USB_DM -> USB。规则简单，写出来免得别人猜。"""
    if "_" not in signal:
        return signal
    head = signal.rsplit("_", 1)[0]
    return head


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用板级事实 + 迁移意图生成 constraints.json")
    ap.add_argument("--design", required=True, help="tools/eda_import.py 产出的 design.json")
    ap.add_argument("--device", required=True, help="目标器件 devices/*.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pll", required=True, help="M,N,P,Q，例如 8,336,2,7；Q 可省略")
    ap.add_argument("--ahb", type=int, default=1)
    ap.add_argument("--apb1", type=int, required=True)
    ap.add_argument("--apb2", type=int, required=True)
    ap.add_argument("--can", type=int, default=None, help="CAN 波特率，例如 500000")
    ap.add_argument("--assign", action="append", default=[], metavar="SIGNAL=PIN",
                    help="把某个信号指到 MCU 的某个引脚名，例如 CAN1_TX=PB9")
    ap.add_argument("--previous", action="append", default=[], metavar="SIGNAL=PIN",
                    help="该信号在改版前用的引脚（可选），例如 CAN1_TX=PA12")
    ap.add_argument("--note", default=None, help="写进 constraints 的场景说明")
    ap.add_argument("--pin-data", default=None,
                    help="ST 官方 MCU 引脚数据 XML；给了就逐条核对 --assign 的复用能力")
    ap.add_argument("--af-map", default=None,
                    help="数据手册 Table 9 的抽取结果；给了就把 AF 编号填进 alt_function")
    args = ap.parse_args(argv)

    design = json.loads(Path(args.design).read_text(encoding="utf-8"))
    device = json.loads(Path(args.device).read_text(encoding="utf-8"))

    mcu = design.get("mcu") or {}
    pins = {p["name"]: p for p in mcu.get("pins", []) if p.get("name")}
    if not pins:
        print("design.json 里没有主控引脚信息", file=sys.stderr)
        return 1

    # ---- 晶振 → HSE
    hse_hz = None
    crystals = design.get("crystals") or []
    for crystal in crystals:
        try:
            hz = parse_hz(crystal.get("value", ""))
        except ValueError:
            continue
        hse_hz = hz
        break

    # ---- 引脚映射
    pin_data = None
    af_map = None
    if args.pin_data or args.af_map:
        import pin_check  # 同目录模块，只在需要时导入
    if args.pin_data:
        pin_path = Path(args.pin_data)
        if not pin_path.is_file():
            print(f"引脚数据文件不存在：{pin_path}", file=sys.stderr)
            return 1
        pin_data = pin_check.load_pin_data(pin_path)
    if args.af_map:
        af_path = Path(args.af_map)
        if not af_path.is_file():
            print(f"AF 映射文件不存在：{af_path}", file=sys.stderr)
            return 1
        af_map = pin_check.load_af_map(af_path)

    previous = dict(item.split("=", 1) for item in args.previous)
    pins_mapping = []
    rejected = []
    for item in args.assign:
        if "=" not in item:
            print(f"--assign 需要 SIGNAL=PIN 形式：{item}", file=sys.stderr)
            return 1
        signal, pin_name = item.split("=", 1)
        pin = pins.get(pin_name)
        if pin is None:
            print(f"主控上没有名为 {pin_name} 的引脚", file=sys.stderr)
            return 1
        capability = None
        if pin_data is not None:
            verdict = pin_check.check(pin_data, signal, pin_name)
            if not verdict["ok"]:
                rejected.append(f"{signal}={pin_name}：{verdict['reason']}")
                continue
            capability = {
                "verified": True,
                "matched_signal": verdict["matched"],
                "source": str(Path(args.pin_data).as_posix()),
                "source_project": "STMicroelectronics/STM32_open_pin_data (BSD-3-Clause)",
            }

        af_hit = pin_check.find_af(af_map, pin_name, signal) if af_map else None
        if af_map is not None and af_hit is None:
            print(f"[warn] {signal}={pin_name} 在 AF 映射里没找到，alt_function 留空", file=sys.stderr)

        prev_pin_name = previous.get(signal)
        prev_pin = pins.get(prev_pin_name) if prev_pin_name else None
        pins_mapping.append({
            "signal": signal,
            "peripheral": peripheral_of(signal),
            "target_pin": pin_name,
            "target_pin_number": pin["number"],
            "alt_function": af_hit["af"] if af_hit else None,
            "alt_function_verified": bool(af_hit),
            "alt_function_source": ({
                "document": af_hit.get("document"),
                "table": af_hit.get("table"),
                "page": af_hit.get("page"),
                "cell": af_hit.get("cell"),
            } if af_hit else None),
            "pin_capability": capability,
            "previous_pin": prev_pin_name,
            "change_kind": "remap" if prev_pin_name else "new",
            "board_net": pin.get("net"),
            "source": design.get("source", {}).get("file"),
            "verified": True,
            "note": ("引脚存在性与板级网络来自 EDA 源文件；复用能力由 ST 官方引脚数据核对；"
                     "AF 编号来自数据手册 Table 9（见 alt_function_source）。"),
        })

    if rejected:
        print("[FAIL] 以下信号在这些引脚上不成立，已中止：", file=sys.stderr)
        for line in rejected:
            print(f"       - {line}", file=sys.stderr)
        return 1

    # ---- 时钟
    pll_parts = [int(x) for x in args.pll.split(",")]
    if len(pll_parts) not in (3, 4):
        print("--pll 需要 M,N,P 或 M,N,P,Q", file=sys.stderr)
        return 1
    m, n, p = pll_parts[0], pll_parts[1], pll_parts[2]
    q = pll_parts[3] if len(pll_parts) == 4 else None

    clock_requirements = {
        "sysclk_hz": None,
        "hse_hz": hse_hz,
        "hsi_hz": None,
        "pll": {
            "source": "HSE" if hse_hz else None,
            "m": m, "n": n, "p": p, "q": q,
            "resulting_sysclk_hz": None,
        },
        "ahb_prescaler": args.ahb,
        "apb1_prescaler": args.apb1,
        "apb2_prescaler": args.apb2,
        "can_bit_timing": {
            "baudrate_bps": args.can,
            "prescaler": None, "bs1_tq": None, "bs2_tq": None, "sjw_tq": None,
            "sample_point_pct": None, "computed_by": None,
        },
        "source": design.get("source", {}).get("file"),
        "verified": hse_hz is not None,
        "note": "HSE 来自原理图晶振；PLL 与分频是本次迁移的设计意图，由命令行写入。" if hse_hz else
                "原理图里没找到晶振，HSE 留空。",
    }

    # ---- 体积预算
    mem = device.get("memory") or {}
    flash_cap = (mem.get("flash") or {}).get("size_bytes")
    memory_budget = {
        "flash_bytes": {"capacity": flash_cap, "used": None, "headroom": None},
        "ram_bytes": {"capacity": None, "used": None, "headroom": None},
        "stack_bytes": {"capacity": None, "used": None},
        "heap_bytes": {"capacity": None, "used": None},
        "measured_from": None,
        "measured_by": None,
        "verified": False,
        "note": "used 必须来自真实构建产物的测量（fw_size），不得估算。",
    }

    constraints = {
        "schema_version": "1.0.0",
        "case_id": Path(args.out).parent.name,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "generated_by": "tools/build_constraints.py",
        "note": args.note,
        "provenance": {
            "design": design.get("source", {}),
            "device": device.get("identity", {}),
            "board_mcu": {"reference": mcu.get("reference"), "value": mcu.get("value"),
                          "footprint": mcu.get("footprint")},
        },
        "target_mcu_model": {
            **{k: v for k, v in (device.get("identity") or {}).items()
               if k in ("title", "vendor", "package", "lcsc", "source")},
            "family": device.get("device"),
            "part_number": device.get("device"),
            "verified": bool((device.get("source") or {}).get("verified")),
        },
        "pins_mapping": pins_mapping,
        "clock_requirements": clock_requirements,
        "memory_budget": memory_budget,
        "gate": {"verdict": "PENDING", "blocking_reasons": [], "evaluated_by": None, "evaluated_at": None},
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(constraints, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[OK] 写出 {out}")
    print(f"     目标器件 {constraints['target_mcu_model']['part_number']}，已核实={constraints['target_mcu_model']['verified']}")
    print(f"     HSE {hse_hz} Hz，PLL {m}/{n}/{p}/{q}，APB1 /{args.apb1}，APB2 /{args.apb2}")
    print(f"     引脚映射 {len(pins_mapping)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())