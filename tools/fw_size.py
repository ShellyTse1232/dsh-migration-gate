#!/usr/bin/env python3
"""fw_size —— 从真实 ELF 产物测量 Flash / RAM 占用，不估、不猜。

测量规则（嵌入式链接的通行口径）：
  * Flash 占用 = 只读且加载的段(.text/.rodata/.isr_vector 等)
                + 有初值且加载的可写段(.data，初值存在 Flash 里)
  * RAM 占用   = 所有可写且加载的段(.data 运行副本 + .bss)
  * SHT_NOBITS(.bss) 不占 Flash，只占 RAM

限制（如实写在报告里，不靠用户自己想起来）：
  * 栈、堆通常不在 ELF 里，本工具测不到；它们要单独给预算。
  * 需要 ELF 是 ARM 32 位小端；其他格式直接 PENDING。

结论与退出码：PASS=0  FAIL=1  PENDING=2
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"
EXIT = {PASS: 0, FAIL: 1, PENDING: 2}

REPO = Path(__file__).resolve().parent.parent

SHF_WRITE = 0x1
SHF_ALLOC = 0x2
SHT_NOBITS = 8
SHT_NULL = 0


class ElfError(Exception):
    pass


# ---------------------------------------------------------------- ELF 解析

def parse_elf32(path: Path) -> dict:
    """解析 ELF32 头与节表。只读需要的字段，不做完整校验。"""
    raw = path.read_bytes()
    if len(raw) < 52 or raw[:4] != b"\x7fELF":
        raise ElfError("不是 ELF 文件")

    ei_class = raw[4]
    ei_data = raw[5]
    if ei_class != 1:
        raise ElfError(f"不是 32 位 ELF（EI_CLASS={ei_class}）")
    if ei_data not in (1, 2):
        raise ElfError(f"未知字节序（EI_DATA={ei_data}）")

    endian = "<" if ei_data == 1 else ">"
    hdr = struct.unpack_from(endian + "HHIIIIIHHHHHH", raw, 16)
    (e_type, e_machine, _e_version, e_entry, _e_phoff, e_shoff, _e_flags,
     _e_ehsize, _e_phentsize, _e_phnum, e_shentsize, e_shnum, e_shstrndx) = hdr

    if e_shoff == 0 or e_shnum == 0:
        raise ElfError("没有节表（e_shoff/e_shnum 为 0）")
    if e_shentsize != 40:
        raise ElfError(f"节表项大小异常：{e_shentsize}")

    sh_fmt = endian + "IIIIIIIIII"
    raw_sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        if off + 40 > len(raw):
            raise ElfError("节表越界")
        raw_sections.append(struct.unpack_from(sh_fmt, raw, off))

    # 节名表
    names = []
    if 0 <= e_shstrndx < len(raw_sections):
        st_off = raw_sections[e_shstrndx][4]
        st_size = raw_sections[e_shstrndx][5]
        strtab = raw[st_off:st_off + st_size]
    else:
        strtab = b""

    for (sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size,
         _sh_link, _sh_info, _sh_addralign, _sh_entsize) in raw_sections:
        end = strtab.find(b"\0", sh_name)
        name = strtab[sh_name:end if end >= 0 else None].decode("latin-1") if strtab else ""
        names.append({
            "name": name,
            "type": sh_type,
            "flags": sh_flags,
            "addr": sh_addr,
            "size": sh_size,
        })

    return {
        "e_type": e_type,
        "e_machine": e_machine,
        "entry": e_entry,
        "sections": names,
    }


# ---------------------------------------------------------------- 测量

#: 链接脚本常把栈/堆预留成 NOBITS 段（.stack、._user_heap_stack …）。名字能认出来就能测。
STACK_HEAP_RE = re.compile(r"(stack|heap)", re.I)


def classify_reserved(name: str) -> str | None:
    """把一个段名归到 stack / heap / combined / None。"""
    if not STACK_HEAP_RE.search(name):
        return None
    has_stack = "stack" in name.lower()
    has_heap = "heap" in name.lower()
    if has_stack and has_heap:
        return "combined"
    return "stack" if has_stack else "heap"


def region_of(addr: int, regions: list[dict]) -> dict | None:
    for r in regions:
        start, size = int(r["start"], 0), int(r["size_bytes"])
        if start <= addr < start + size:
            return r
    return None


def measure(sections: list[dict], device: dict) -> dict:
    """按通行口径结算。返回分项与合计，不判 PASS/FAIL。"""
    mem = device.get("memory") or {}
    flash_cap = ((mem.get("flash") or {}).get("size_bytes"))
    regions = mem.get("regions") or []

    flash_used = 0
    ram_per_region = {r["name"]: 0 for r in regions}
    ram_used_total = 0
    unknown = []
    detail = []
    reserved = {"stack_bytes": 0, "heap_bytes": 0, "combined_bytes": 0, "sections": []}

    for s in sections:
        if s["type"] == SHT_NULL:
            continue
        if not (s["flags"] & SHF_ALLOC):
            continue  # 调试信息、符号表等不落片
        if s["size"] == 0:
            continue

        writable = bool(s["flags"] & SHF_WRITE)
        nobits = s["type"] == SHT_NOBITS
        name = s["name"] or f"<unnamed@{hex(s['addr'])}>"

        if not writable:
            flash_used += s["size"]
            detail.append({"section": name, "where": "FLASH", "bytes": s["size"]})
        else:
            if not nobits:
                flash_used += s["size"]  # .data 初值随镜像烧进 Flash
                detail.append({"section": name, "where": "FLASH", "bytes": s["size"],
                               "note": "存储初值"})
            ram_used_total += s["size"]
            kind = classify_reserved(name) if nobits else None
            if kind is not None:
                key = {"stack": "stack_bytes", "heap": "heap_bytes", "combined": "combined_bytes"}[kind]
                reserved[key] += s["size"]
                reserved["sections"].append({"section": name, kind: True, "bytes": s["size"]})
            r = region_of(s["addr"], regions)
            if r:
                ram_per_region[r["name"]] += s["size"]
                detail.append({"section": name, "where": f"RAM:{r['name']}", "bytes": s["size"]})
            else:
                unknown.append({"section": name, "addr": hex(s["addr"]), "bytes": s["size"]})
                detail.append({"section": name, "where": "RAM:未登记区域", "bytes": s["size"]})

    return {
        "flash": {"capacity_bytes": flash_cap, "used_bytes": flash_used,
                  "headroom_bytes": (flash_cap - flash_used) if flash_cap else None},
        "ram": {"used_bytes": ram_used_total, "per_region": ram_per_region},
        "unknown_regions": unknown,
        "reserved": reserved,
        "sections": detail,
    }


def evaluate(elf_path: Path | None, device: dict, constraints: dict | None = None) -> dict:
    report = {"verdict": PENDING, "reasons": [], "warnings": [], "computed": {}}

    if elf_path is None or not elf_path.is_file():
        report["reasons"].append(f"没有可测量的 ELF 产物：{elf_path}")
        return report

    try:
        elf = parse_elf32(elf_path)
    except ElfError as exc:
        report["reasons"].append(f"ELF 解析失败：{exc}")
        return report

    m = measure(elf["sections"], device)
    mem = device.get("memory") or {}
    flash_cap = m["flash"]["capacity_bytes"]
    regions = mem.get("regions") or []

    # 约束文件里若填了容量，以约束为准（它才是本 case 的预算）
    budget = ((constraints or {}).get("memory_budget") or {}).get("flash_bytes") or {}
    if budget.get("capacity") is not None:
        flash_cap = int(budget["capacity"])
        m["flash"]["capacity_bytes"] = flash_cap
        m["flash"]["headroom_bytes"] = flash_cap - m["flash"]["used_bytes"]

    # 分区表缺失时不能把 RAM 容量当成 0：0 容量会把"未测量"误判成"超限"。
    if regions:
        ram_cap = sum(int(r["size_bytes"]) for r in regions)
    else:
        ram_cap = (mem.get("ram_total") or {}).get("size_bytes")
    m["ram"]["capacity_bytes"] = ram_cap
    m["ram"]["headroom_bytes"] = (ram_cap - m["ram"]["used_bytes"]) if ram_cap is not None else None

    report["computed"] = {
        "elf": str(elf_path),
        "machine": hex(elf["e_machine"]),
        "flash": m["flash"],
        "ram": m["ram"],
        "regions": [
            {
                "name": r["name"],
                "capacity_bytes": int(r["size_bytes"]),
                "used_bytes": m["ram"]["per_region"].get(r["name"], 0),
                "headroom_bytes": int(r["size_bytes"]) - m["ram"]["per_region"].get(r["name"], 0),
            } for r in regions
        ],
        "reserved": m["reserved"],
        "sections": m["sections"],
    }

    if m["unknown_regions"]:
        report["warnings"].append(
            f"{len(m['unknown_regions'])} 个段落在未登记的内存区域，已计入 RAM 合计但无法归区："
            + ", ".join(f"{x['section']}@{x['addr']}" for x in m["unknown_regions"][:5])
        )

    reserved = m["reserved"]
    reserved_total = reserved["stack_bytes"] + reserved["heap_bytes"] + reserved["combined_bytes"]
    if reserved_total:
        names = "、".join(x["section"] for x in reserved["sections"])
        report["warnings"].append(
            f"RAM 里含链接脚本预留的栈/堆 {reserved_total} B（{names}），已计入 RAM 合计。"
            "这些是链接脚本用位置计数器预留的字节，不对应任何 C 变量。"
        )
    else:
        report["warnings"].append(
            "ELF 里没有栈/堆预留段（链接脚本没把它们做成 section），本工具测不到；"
            "请在 memory_budget 里单独给预算。"
        )

    over_flash = flash_cap is not None and m["flash"]["used_bytes"] > flash_cap
    over_ram = ram_cap is not None and m["ram"]["used_bytes"] > ram_cap
    # 容量的证据和时钟上限的证据不是一回事：容量取自公开器件库（有 URL、有拉取时间），
    # 时钟上限是手册转录（要逐条核对）。两者分开标注，不用一个开关糊过去。
    capacity_verified = bool(mem.get("capacity_verified")) or bool((device.get("source") or {}).get("verified"))

    if over_flash or over_ram:
        if not capacity_verified:
            report["verdict"] = PENDING
            report["reasons"].append(
                "实测已超容量，但容量常数未核实（memory.capacity_verified=false），"
                "核实后即为 FAIL"
            )
        else:
            report["verdict"] = FAIL
            if over_flash:
                report["reasons"].append(
                    f"Flash 超限：{m['flash']['used_bytes']} > {flash_cap} 字节"
                    f"（超 {m['flash']['used_bytes'] - flash_cap}）"
                )
            if over_ram:
                report["reasons"].append(
                    f"RAM 超限：{m['ram']['used_bytes']} > {ram_cap} 字节"
                    f"（超 {m['ram']['used_bytes'] - ram_cap}）"
                )
    elif not capacity_verified:
        report["verdict"] = PENDING
        report["reasons"].append("容量常数未核实（memory.capacity_verified=false），不能签发 PASS")
    else:
        report["verdict"] = PASS

    return report


# ---------------------------------------------------------------- 输出

def _kb(n) -> str:
    if n is None:
        return "未知"
    return f"{n} B ({n / 1024:.1f} KB)"


def render(report: dict) -> str:
    L = [f"结论：{report['verdict']}"]
    c = report.get("computed") or {}
    if c:
        f = c["flash"]
        shown_cap = f["capacity_bytes"]
        L += ["", "Flash",
              f"  容量 {_kb(shown_cap)}",
              f"  已用 {_kb(f['used_bytes'])}",
              f"  余量 {_kb(f['headroom_bytes']) if f['headroom_bytes'] is not None else '未知'}"]
        r = c["ram"]
        L += ["", "RAM",
              f"  已用 {_kb(r['used_bytes'])}",
              f"  合计容量 {_kb(r['capacity_bytes'])}"]
        for reg in c["regions"]:
            L.append(f"    {reg['name']:<8} 已用 {_kb(reg['used_bytes']):<22} "
                     f"余量 {_kb(reg['headroom_bytes'])}")

        res = c.get("reserved") or {}
        parts = []
        if res.get("stack_bytes"):
            parts.append(f"栈 {_kb(res['stack_bytes'])}")
        if res.get("heap_bytes"):
            parts.append(f"堆 {_kb(res['heap_bytes'])}")
        if res.get("combined_bytes"):
            parts.append(f"栈+堆 {_kb(res['combined_bytes'])}")
        if parts:
            L.append("  预留    " + "，".join(parts) + "（链接脚本段，已计入 RAM）")

        secs = c.get("sections") or []
        if secs:
            L += ["", "按段明细"]
            for s in secs:
                note = f"  ({s['note']})" if s.get("note") else ""
                L.append(f"  {s['section']:<20} {s['where']:<14} {s['bytes']:>8} B{note}")

    if report.get("warnings"):
        L += ["", "注意"]
        L += [f"  - {w}" for w in report["warnings"]]
    if report.get("reasons"):
        L += ["", "原因"]
        L += [f"  - {x}" for x in report["reasons"]]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从 ELF 测量 Flash / RAM 占用")
    ap.add_argument("--elf", required=True, help="ELF 文件路径")
    ap.add_argument("--device", default=str(REPO / "devices" / "stm32f407vgt6.json"))
    ap.add_argument("--constraints", default=str(REPO / "constraints.json"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    device = json.loads(Path(args.device).read_text(encoding="utf-8"))
    cpath = Path(args.constraints)
    constraints = json.loads(cpath.read_text(encoding="utf-8")) if cpath.is_file() else {}

    report = evaluate(Path(args.elf), device, constraints)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())