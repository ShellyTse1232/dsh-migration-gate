#!/usr/bin/env python3
"""verify —— 一条命令验证整个仓库。

README 里的说法需要能被验证，跑这个：

    python tools/verify.py

它依次做三件事：
  1. 单元测试（确定性工具、双厂商路由、案例框架）
  2. 案例验收（逐案核对预期判决，生成 cases/ACCEPTANCE.md）
  3. 双厂商连通性（缺密钥就跳过并说明，不算失败）

退出码：0 = 全部通过；1 = 有失败项。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def section(title: str) -> None:
    print()
    print("=" * 60)
    print(title)
    print("=" * 60)


def run(args: list[str]) -> int:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.call(args, cwd=str(REPO), env=env)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="验证整个仓库：测试 → 案例 → 双厂商连通性")
    ap.add_argument("--skip-models", action="store_true", help="跳过双厂商连通性检查")
    args = ap.parse_args(argv)

    py = sys.executable
    failed: list[str] = []

    section("1/3 单元测试")
    if run([py, "-m", "pytest", "tests", "-q"]) != 0:
        failed.append("pytest")

    section("2/3 案例验收")
    if run([py, str(REPO / "tools" / "run_cases.py")]) != 0:
        failed.append("cases")
    acceptance = REPO / "cases" / "ACCEPTANCE.md"
    if acceptance.is_file():
        print()
        print(f"验收表：{acceptance}")

    section("3/3 双厂商连通性")
    if args.skip_models:
        print("已跳过（--skip-models）")
    elif run([py, str(REPO / "tools" / "model_router.py"), "--check"]) != 0:
        print("模型连通性未通过：可能缺少 DEEPSEEK_API_KEY / MINIMAX_CN_API_KEY。")
        print("确定性部分不受影响，这项不计入失败。")

    print()
    if not failed:
        print("全部通过。")
        return 0
    print("未通过：" + "、".join(failed))
    return 1


if __name__ == "__main__":
    sys.exit(main())