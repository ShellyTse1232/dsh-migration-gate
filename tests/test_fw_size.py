import copy
import json
import struct
from pathlib import Path

import pytest

import fw_size as fw

REPO = Path(__file__).resolve().parent.parent
DEVICE = json.loads((REPO / "devices" / "stm32f407vgt6.json").read_text(encoding="utf-8"))

SHT_PROGBITS, SHT_NOBITS, SHT_STRTAB = 1, 8, 3
SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR = 1, 2, 4


# ------------------------------------------------------------ 造一个合法 ELF32

def build_elf32(path: Path, sections: list[dict]) -> Path:
    """没有编译器，就按规范手搓一个最小 ELF32，用来验证解析器。"""
    blob = bytearray(b"\0")
    name_off = {}
    for s in sections:
        name_off[s["name"]] = len(blob)
        blob += s["name"].encode("latin-1") + b"\0"
    strtab_idx = len(sections) + 1
    name_off[".shstrtab"] = len(blob)
    blob += b".shstrtab\0"

    body = bytearray()
    base = 52
    for s in sections:
        if (base + len(body)) % 4:
            body += b"\0" * (4 - (base + len(body)) % 4)
        s["offset"] = base + len(body)
        if s["type"] != SHT_NOBITS:
            data = s.get("data") or b"\0" * s["size"]
            assert len(data) == s["size"], "样本数据长度必须与节大小一致"
            body += data

    if (base + len(body)) % 4:
        body += b"\0" * (4 - (base + len(body)) % 4)
    strtab_off = base + len(body)
    body += blob
    while (base + len(body)) % 4:
        body += b"\0"
    shoff = base + len(body)

    hdrs = bytearray()
    hdrs += struct.pack("<IIIIIIIIII", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    for s in sections:
        hdrs += struct.pack("<IIIIIIIIII",
                            name_off[s["name"]], s["type"], s["flags"], s["addr"],
                            s["offset"], s["size"], 0, 0, 4, 0)
    hdrs += struct.pack("<IIIIIIIIII",
                        name_off[".shstrtab"], SHT_STRTAB, 0, 0,
                        strtab_off, len(blob), 0, 0, 1, 0)

    ident = b"\x7fELF" + bytes([1, 1, 1]) + b"\0" * 9
    ehdr = struct.pack("<16sHHIIIIIHHHHHH",
                       ident, 2, 40, 1, 0, 0, shoff, 0x05000200,
                       52, 0, 0, 40, len(sections) + 2, strtab_idx)

    path.write_bytes(ehdr + bytes(body) + bytes(hdrs))
    return path


def sample_sections():
    return [
        {"name": ".text", "type": SHT_PROGBITS, "flags": SHF_ALLOC | SHF_EXECINSTR,
         "addr": 0x08000000, "size": 100},
        {"name": ".rodata", "type": SHT_PROGBITS, "flags": SHF_ALLOC,
         "addr": 0x08000064, "size": 20},
        {"name": ".data", "type": SHT_PROGBITS, "flags": SHF_ALLOC | SHF_WRITE,
         "addr": 0x20000000, "size": 50, "data": b"\xAA" * 50},
        {"name": ".bss", "type": SHT_NOBITS, "flags": SHF_ALLOC | SHF_WRITE,
         "addr": 0x20000032, "size": 200},
    ]


@pytest.fixture
def elf(tmp_path):
    return build_elf32(tmp_path / "app.elf", sample_sections())


def verified_device():
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = True
    return dev


def library_capacity_device():
    """容量来自公开器件库（有 URL）、时钟上限未核实——这两件事互不影响。"""
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = False
    dev["memory"]["capacity_verified"] = True
    return dev


def unverified_capacity_device():
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = False
    dev["memory"]["capacity_verified"] = False
    return dev


# ------------------------------------------------------------ 解析

def test_parse_reads_section_names(elf):
    parsed = fw.parse_elf32(elf)
    names = [s["name"] for s in parsed["sections"]]
    for expected in (".text", ".rodata", ".data", ".bss", ".shstrtab"):
        assert expected in names


def test_measure_counts_flash_and_ram_correctly(elf):
    m = fw.measure(fw.parse_elf32(elf)["sections"], DEVICE)
    # Flash = .text 100 + .rodata 20 + .data 初值 50
    assert m["flash"]["used_bytes"] == 170
    # RAM = .data 50 + .bss 200
    assert m["ram"]["used_bytes"] == 250
    assert m["ram"]["per_region"]["SRAM1"] == 250
    assert m["unknown_regions"] == []


def test_nobits_does_not_occupy_flash(elf):
    sections = fw.parse_elf32(elf)["sections"]
    flash_with_bss = fw.measure(sections, DEVICE)["flash"]["used_bytes"]
    stripped = [s for s in sections if s["name"] != ".bss"]
    flash_without_bss = fw.measure(stripped, DEVICE)["flash"]["used_bytes"]
    assert flash_with_bss == flash_without_bss == 170


# ------------------------------------------------------------ 结论

def test_verified_and_roomy_passes(elf):
    rep = fw.evaluate(elf, verified_device(), {})
    assert rep["verdict"] == fw.PASS, rep["reasons"]


def test_unverified_capacity_never_passes(elf):
    rep = fw.evaluate(elf, unverified_capacity_device(), {})
    assert rep["verdict"] == fw.PENDING
    assert any("未核实" in r for r in rep["reasons"])


def test_library_capacity_is_enough_for_size_verdict(elf):
    # 容量有出处，就可以对体积下结论；时钟上限未核实不影响这一条。
    rep = fw.evaluate(elf, library_capacity_device(), {})
    assert rep["verdict"] == fw.PASS


def test_over_budget_fails_when_verified(elf):
    constraints = {"memory_budget": {"flash_bytes": {"capacity": 100}}}
    rep = fw.evaluate(elf, verified_device(), constraints)
    assert rep["verdict"] == fw.FAIL
    assert any("超限" in r for r in rep["reasons"])


def test_over_budget_with_unverified_capacity_is_pending(elf):
    constraints = {"memory_budget": {"flash_bytes": {"capacity": 100}}}
    rep = fw.evaluate(elf, unverified_capacity_device(), constraints)
    assert rep["verdict"] == fw.PENDING


def test_missing_elf_is_pending(tmp_path):
    rep = fw.evaluate(tmp_path / "nope.elf", verified_device(), {})
    assert rep["verdict"] == fw.PENDING
    assert rep["reasons"]


def test_non_elf_file_is_pending(tmp_path):
    bad = tmp_path / "bad.elf"
    bad.write_bytes(b"not an elf at all")
    rep = fw.evaluate(bad, verified_device(), {})
    assert rep["verdict"] == fw.PENDING

# ------------------------------------------------------------ 栈/堆预留段

def test_classify_reserved_names():
    assert fw.classify_reserved(".stack") == "stack"
    assert fw.classify_reserved(".heap") == "heap"
    assert fw.classify_reserved("._user_heap_stack") == "combined"
    assert fw.classify_reserved(".text") is None


def test_reserved_stack_section_is_measured(tmp_path):
    sections = sample_sections() + [
        {"name": ".stack", "type": SHT_NOBITS, "flags": SHF_ALLOC | SHF_WRITE,
         "addr": 0x20000200, "size": 1024},
    ]
    elf = build_elf32(tmp_path / "app.elf", sections)
    rep = fw.evaluate(elf, verified_device(), {})
    res = rep["computed"]["reserved"]
    assert res["stack_bytes"] == 1024
    assert any("预留的栈/堆" in w for w in rep["warnings"])


def test_missing_stack_section_is_reported_as_unmeasurable(elf):
    rep = fw.evaluate(elf, verified_device(), {})
    assert any("没有栈/堆预留段" in w for w in rep["warnings"])
