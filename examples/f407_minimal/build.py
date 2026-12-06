#!/usr/bin/env python3
"""build —— 用本地 xPack ARM GCC 编译一个最小 STM32F407 固件。

工具链不入库（体积大），获取方式见 docs/BUILD.md。脚本只做三件事：找编译器、
按固定参数编译链接、打印产物尺寸。

用法：
    python examples/f407_minimal/build.py --out cases/case_b_clock/fw.elf
"""

from __future__ import annotations

import argparse
import glob
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent


def find_gcc() -> Path:
    env = shutil.which("arm-none-eabi-gcc")
    if env:
        return Path(env)
    patterns = [
        str(REPO / ".toolchain" / "xpack-arm-none-eabi-gcc-*" / "bin" / "arm-none-eabi-gcc.exe"),
        str(REPO / ".toolchain" / "**" / "bin" / "arm-none-eabi-gcc.exe"),
    ]
    for pattern in patterns:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return Path(hits[-1])
    raise SystemExit(
        "没找到 arm-none-eabi-gcc。先按 docs/BUILD.md 把工具链解压到 .toolchain/，"
        "或把 arm-none-eabi-gcc 放进 PATH。"
    )


def find_tool(gcc: Path, name: str) -> Path:
    candidate = gcc.with_name(f"arm-none-eabi-{name}" + (".exe" if gcc.suffix == ".exe" else ""))
    return candidate if candidate.is_file() else gcc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="编译最小 STM32F407 固件")
    ap.add_argument("--out", default=str(HERE / "build" / "f407_minimal.elf"))
    args = ap.parse_args(argv)

    gcc = find_gcc()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    mapfile = out.with_suffix(".map")

    cmd = [
        str(gcc),
        "-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=soft",
        "-Os", "-ffunction-sections", "-fdata-sections",
        "-Wall", "-Wextra", "-nostdlib",
        "-T", str(HERE / "link.ld"),
        str(HERE / "startup.c"), str(HERE / "main.c"),
        "-o", str(out),
        f"-Wl,-Map={mapfile}", "-Wl,--gc-sections", "-Wl,--print-memory-usage",
    ]
    print("$", " ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    if result.returncode != 0:
        return result.returncode

    size = find_tool(gcc, "size")
    subprocess.run([str(size), str(out)])
    print(f"\n产物：{out}（{out.stat().st_size} 字节，含调试信息）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
