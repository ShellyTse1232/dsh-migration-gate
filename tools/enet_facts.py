#!/usr/bin/env python3
"""enet_facts —— 把真实工程导出的网表（.enet）转成门禁认识的硬件事实。

为什么需要它
------------
`tools/gate.py` 的第一道校验是型号一致性，输入是 `old_device.json`。此前这个文件是
手工写的（或由已废弃的 KiCad 解析器产出）。有了 `.enet`，型号可以直接从**真实工程**里读，
不用抄、不用猜。

规矩
----
- 只填网表里**确实存在**的字段，取不到的写 `null`，并说明为什么取不到。
- 选主控靠**引脚数最多**这条可判定的规则，不靠型号正则；有疑问用 `--designator` 指定。
- 输出带 `_source`（网表路径 + sha256），便于回溯到具体某次导出。

用法
----
    python tools/enet_facts.py netlist.enet --out old_device.json
    python tools/enet_facts.py netlist.enet --designator U3 --out old_device.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

#: 晶体值：25MHz / 8 MHz / 32.768kHz 这类带单位的频率写法。
CRYSTAL_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:M|k)Hz", re.I)


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "components" not in data and "value" in data:
        data = json.loads(data["value"]["text"])
    if not isinstance(data, dict) or "components" not in data:
        raise ValueError(f"{path} 不是 JLCEDA 网表：缺少 components")
    return data


def pin_count(comp: dict) -> int:
    return len(comp.get("pinInfoMap") or {})


def pick_mcu(nl: dict, designator: str | None = None) -> tuple[str, dict, str]:
    """返回 (componentId, component, 选中理由)。

    规则：指定了位号就按位号；否则取引脚数最多的元件。
    引脚数相同再看位号是否以 U 开头，最后按位号排序，保证结果可复现。
    """
    comps = nl.get("components") or {}
    if designator:
        for cid, comp in comps.items():
            if str((comp.get("props") or {}).get("Designator", "")).upper() == designator.upper():
                return cid, comp, f"按 --designator {designator} 指定"
        raise ValueError(f"找不到位号 {designator}")

    if not comps:
        raise ValueError("网表里没有元件")

    def key(item):
        cid, comp = item
        d = str((comp.get("props") or {}).get("Designator", ""))
        return (-pin_count(comp), 0 if d.upper().startswith("U") else 1, d, cid)

    cid, comp = sorted(comps.items(), key=key)[0]
    reason = f"引脚数最多（{pin_count(comp)} 脚）"
    return cid, comp, reason


def board_pins(nl: dict, cid: str) -> list[dict]:
    """主控的引脚 -> 网络表，按引脚名排序。

    这是「旧板→新板」网表 diff 的原料：门禁拿它和另一版工程的事实逐脚比对。
    只报网表里存在的引脚，没有网络的写成空串（未连线），不做任何推断。
    """
    comp = (nl.get("components") or {}).get(cid) or {}
    out = []
    for pin in (comp.get("pinInfoMap") or {}).values():
        name = pin.get("name")
        if not name:
            continue
        out.append({"name": name, "net": pin.get("net") or ""})
    out.sort(key=lambda p: p["name"])
    return out


def facts(path: Path, nl: dict, designator: str | None = None,
          provenance: str | None = None) -> dict:
    cid, comp, reason = pick_mcu(nl, designator)
    props = comp.get("props") or {}

    def prop(*names):
        for n in names:
            v = props.get(n)
            if isinstance(v, str) and v.strip() and v.strip() != "=":
                return v.strip()
        return None

    part = prop("Manufacturer Part", "Supplier Part", "LCSC Part Name", "Name")
    package = None
    note_pkg = "网表只存封装的 uuid，不含封装名；需另查器件库才能填"

    # 晶体：网表没有专用字段。只认「位号 X/Y 开头」且「值形如 25MHz」两条同时成立，
    # 免得把磁珠的 "@100MHz"、芯片简介里的 "168 MHz" 也算进来。
    crystals = []
    for other in (nl.get("components") or {}).values():
        op = other.get("props") or {}
        d = str(op.get("Designator") or "")
        if not d.upper().startswith(("X", "Y")):
            continue
        hit = next((v for v in op.values()
                    if isinstance(v, str) and CRYSTAL_RE.search(v)), None)
        if hit:
            crystals.append({"designator": d, "value": hit})

    result = {
        "_comment": "由 tools/enet_facts.py 从真实工程网表生成；只含网表里存在的字段。",
        "_source": {
            "enet": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
        "_selection": {
            "component_id": cid,
            "designator": props.get("Designator"),
            "pins": pin_count(comp),
            "reason": reason,
        },
        "mcu": {
            "part_number": part,
            "designator": props.get("Designator"),
            "vendor": prop("Manufacturer"),
            "package": package,
            "package_note": note_pkg,
            "lcsc": prop("Supplier Part", "LCSC Part"),
            "pin_count": pin_count(comp),
            "source": None,
            "device_ref": None,
        },
        "crystals": crystals,
        "board_pins": board_pins(nl, cid),
    }
    if provenance:
        if provenance not in ("project", "synthetic"):
            raise ValueError(f"未知的来源类型：{provenance}（只认识 project / synthetic）")
        result["_provenance"] = {
            "kind": provenance,
            "enet_sha256": result["_source"]["sha256"],
            "generated_by": "tools/enet_facts.py",
            "note": "网表由客户端导出；工程本体不在仓库内，此处只保留推导结果与摘要。",
        }
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="网表 → 门禁硬件事实（old_device.json / new_board.json）")
    ap.add_argument("enet")
    ap.add_argument("--out", required=True)
    ap.add_argument("--designator", default=None, help="显式指定主控位号，如 U3")
    ap.add_argument("--provenance", default=None, choices=["project", "synthetic"],
                    help="写入 _provenance.kind（真实工程导出用 project；派生/合成件用 synthetic）")
    args = ap.parse_args(argv)

    path = Path(args.enet)
    if not path.is_file():
        print(f"文件不存在：{path}", file=sys.stderr)
        return 2
    try:
        nl = load(path)
        out = facts(path, nl, args.designator, args.provenance)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2

    dest = Path(args.out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    m = out["mcu"]
    print(f"[OK] 主控 {m['designator']} = {m['part_number']}  ({m['pin_count']} 脚)")
    print(f"     选择依据：{out['_selection']['reason']}")
    if not m["part_number"]:
        print("     [!] 网表里没有可用的型号字段")
    print(f"     -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
