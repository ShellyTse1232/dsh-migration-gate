#!/usr/bin/env python3
"""Feasibility probe: build the author's EPOCH-20 firmware (CubeMX + MDK project) with xPack ARM GCC.

Read-only with respect to the author's tree: every output goes to fw_gcc/build/.
The translation-unit list, defines and include paths are taken from MDK-ARM/1.uvprojx,
so nothing is invented; the only substitutions are the two toolchain-specific pieces:
  * startup  : Templates/gcc/startup_stm32f407xx.s  (the Keil one is ARM assembler syntax)
  * linker   : link_f407ve.ld (512 KB Flash / 128 KB RAM, the values the uvprojx itself declares)

    python build_epoch.py            # compile + link
    python build_epoch.py --clean
"""
from __future__ import annotations

import argparse
import glob
import json
import pathlib
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
SRC = pathlib.Path(r"D:\EDA\research\candidates\epoch20\fw\EPOCH-MAIN\1")
REPO = HERE.parents[3]  # build-src → firmware → epoch20 → hardware → 仓库根
BUILD = HERE / "build"
UVPROJX = SRC / "MDK-ARM" / "1.uvprojx"
LINKER = HERE / "link_f407ve.ld"

CFLAGS = [
    "-mcpu=cortex-m4", "-mthumb", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard",
    "-std=gnu11", "-O2", "-ffunction-sections", "-fdata-sections",
    "-Wall", "-Wextra", "-Wno-unused-parameter",
]


def find_gcc() -> pathlib.Path:
    patterns = [
        str(REPO / ".toolchain" / "xpack-arm-none-eabi-gcc-*" / "arm-none-eabi" / "bin" / "arm-none-eabi-gcc.exe"),
        str(REPO / ".toolchain" / "**" / "bin" / "arm-none-eabi-gcc.exe"),
    ]
    for pattern in patterns:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return pathlib.Path(hits[-1])
    raise SystemExit("arm-none-eabi-gcc not found under .toolchain/")


def project_settings() -> dict:
    root = ET.parse(UVPROJX).getroot()
    defines = "".join(d.text or "" for d in root.findall(".//Define"))
    includes = "".join(i.text or "" for i in root.findall(".//IncludePath"))
    files = [f.findtext("FilePath") for f in root.findall(".//File") if f.findtext("FileType") == "1"]
    cpu = root.find(".//Cpu").text
    return {"defines": [d for d in defines.split(",") if d],
            "includes": [i for i in includes.split(";") if i],
            "files": files, "cpu": cpu}


def encoding_of(path: pathlib.Path) -> str:
    data = path.read_bytes()
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "gbk"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", action="store_true")
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args(argv)
    if args.clean and BUILD.exists():
        for p in BUILD.iterdir():
            if p.is_file():
                p.unlink()
    BUILD.mkdir(parents=True, exist_ok=True)
    gcc = find_gcc()
    cfg = project_settings()
    objdir = BUILD / "obj"
    objdir.mkdir(exist_ok=True)

    startup = SRC / "Drivers/CMSIS/Device/ST/STM32F4xx/Source/Templates/gcc/startup_stm32f407xx.s"
    sources = [SRC / "MDK-ARM" / "startup_stm32f407xx.s"]  # placeholder, replaced below
    sources = [startup]
    encodings: dict[str, str] = {}
    for rel in cfg["files"]:
        p = (SRC / "MDK-ARM" / rel).resolve()
        if not p.is_file():
            print(f"MISSING {p}")
            return 2
        sources.append(p)
        if p.suffix == ".c":
            encodings[str(p)] = encoding_of(p)
    non_utf8 = sorted(k for k, v in encodings.items() if v != "utf-8")
    print(f"toolchain : {gcc}")
    print(f"cpu       : {cfg['cpu']}")
    print(f"defines   : {cfg['defines']}")
    print(f"units     : {len(sources)} (1 startup + {len(sources) - 1} C), non-UTF-8 sources: {len(non_utf8)}")
    for k in non_utf8:
        print(f"   gbk: {pathlib.Path(k).name}")

    inc_flags = []
    for inc in cfg["includes"]:
        inc_flags += ["-I", str((SRC / "MDK-ARM" / inc).resolve())]
    def_flags = [f"-D{d}" for d in cfg["defines"]]

    t0 = time.time()
    objects: list[pathlib.Path] = []
    failed = 0
    warnings = 0
    for src in sources:
        obj = objdir / (src.stem + ".o")
        if src.stem == "startup_stm32f407xx":
            obj = objdir / "startup_gcc.o"
        cmd = [str(gcc), *CFLAGS, *def_flags, *inc_flags]
        if encodings.get(str(src)) == "gbk":
            cmd.append("-finput-charset=GBK")
        cmd += ["-c", str(src), "-o", str(obj)]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.stderr.strip():
            warnings += res.stderr.count("warning:")
            if res.returncode != 0 or "-Werror" in sys.argv:
                print(f"--- {src.name}\n{res.stderr.strip()[:3000]}")
            else:
                (objdir / (src.stem + ".log")).write_text(res.stderr, encoding="utf-8")
        if res.returncode != 0:
            failed += 1
        else:
            objects.append(obj)
    print(f"compile   : {len(objects)} ok, {failed} failed, {warnings} warnings, {time.time() - t0:.1f}s")
    if failed:
        return 1

    elf = BUILD / "epoch_main.elf"
    # 链接方式与 ST 自带的 GCC 工程一致（nano + nosys specs）。另外两种都试过并记录在
    # build/link_variants.json：纯 -nostdlib 缺 memset/strlen/__aeabi_uldivmod；
    # -nostartfiles + -lc 会因 libc 的 __libc_init_array 需要 crti.o 的 _init 而失败。
    link = [str(gcc), *CFLAGS[:4], "-specs=nano.specs", "-specs=nosys.specs", "-T", str(LINKER),
            *[str(o) for o in objects],
            "-o", str(elf), f"-Wl,-Map={elf.with_suffix('.map')}", "-Wl,--gc-sections",
            "-Wl,--print-memory-usage"]
    res = subprocess.run(link, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.stdout.strip():
        print(res.stdout.strip())
    if res.stderr.strip():
        print(res.stderr.strip()[:3000], file=sys.stderr)
    if res.returncode != 0:
        return res.returncode
    size = gcc.with_name("arm-none-eabi-size.exe")
    subprocess.run([str(size), str(elf)], check=False)
    objcopy = gcc.with_name("arm-none-eabi-objcopy.exe")
    subprocess.run([str(objcopy), "-O", "binary", str(elf), str(elf.with_suffix(".bin"))], check=False)
    subprocess.run([str(objcopy), "-O", "ihex", str(elf), str(elf.with_suffix(".hex"))], check=False)
    (BUILD / "build_evidence.json").write_text(json.dumps({
        "toolchain": str(gcc), "cpu": cfg["cpu"], "defines": cfg["defines"],
        "units": [str(s) for s in sources], "non_utf8_sources": non_utf8,
        "cflags": CFLAGS, "linker": str(LINKER), "seconds": round(time.time() - t0, 1),
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ELF       : {elf} ({elf.stat().st_size} B incl. debug info)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
