#!/usr/bin/env python3
"""Case A 门禁：型号一致性校验（最小可运行版）。

判据：constraints.json 的 target_mcu_model.part_number 是否等于旧硬件描述的 mcu.part_number。

门禁语义（与 constraints.json 的 contract 一致）：
  PASS     型号一致，且目标型号已核实（verified=true）
  FAIL     型号不一致 —— 立即阻断，后续时钟/体积校验不再执行
  PENDING  关键字段缺失，无法判定 —— 等价于阻断，绝不降级为 PASS

退出码：PASS=0  FAIL=1  PENDING=2
本脚本不做任何物理量计算，只做字符串比对与证据检查。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONSTRAINTS = ROOT / "constraints.json"
OLD_DEVICE = ROOT / "cases" / "case_a" / "old_device.json"

PASS, FAIL, PENDING = 0, 1, 2


def load(path: Path) -> dict:
    if not path.is_file():
        print(f"[PENDING] 输入缺失，无法判定：{path}")
        raise SystemExit(PENDING)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[PENDING] 文件不是合法 JSON，无法判定：{path} ({exc})")
        raise SystemExit(PENDING)


def main() -> int:
    constraints = load(CONSTRAINTS)
    old = load(OLD_DEVICE)

    target = constraints.get("target_mcu_model") or {}
    target_model = (target.get("part_number") or "").strip()
    old_model = ((old.get("mcu") or {}).get("part_number") or "").strip()

    print(f"目标型号 : {target_model or '<未填写>'}")
    print(f"旧型号   : {old_model or '<未填写>'}")

    # 缺数据一律 PENDING——禁止猜测，禁止默认通过。
    if not target_model or not old_model:
        print("[PENDING] 型号字段缺失，无法完成比对，阻断流程。")
        return PENDING

    if target_model.upper() != old_model.upper():
        print("[FAIL] 型号错配，阻断流程！")
        return FAIL

    # 型号一致还不够：没有来源证据的"一致"不能放行。
    if not target.get("verified"):
        print("[PENDING] 型号一致，但目标型号未经手册核实（verified=false），不予放行。")
        return PENDING

    print("[PASS] 型号一致且来源已核实，允许进入下一道校验。")
    return PASS


if __name__ == "__main__":
    sys.exit(main())
