#!/usr/bin/env python3
"""eda_import —— 把真实 EDA 源文件读成结构化的设计事实。

第一个支持的格式是 KiCad 原理图（.kicad_sch）。选它不是因为简单，而是因为它是**源码**：
一份带许可证、进版本库、可 diff 的文本，而不是截图或导出的 PDF。

这个工具只做三件事：
  1. 解析 S 表达式，拿到符号实例、引脚定义、导线、结点、网络标签。
  2. 按几何连接关系求网络（并查集），把每个引脚落到一个网络上。
  3. 输出 design.json —— 结构化事实，带源文件 SHA-256。

它不做的事同样重要：不猜、不补、不推断外设。引脚接在哪个网络上就写哪个网络，
接不上就写 null 并把原因记在 warnings 里。

用法：
    python tools/eda_import.py --sch research/eda/.../bluepill.kicad_sch --out cases/case_a/design.json
    python tools/eda_import.py --sch ... --out ... --mcu U2
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ S 表达式

def parse_sexpr(text: str) -> list:
    """把 S 表达式解析成嵌套列表。字符串是 str，其余 atom 也是 str。

    足够小、足够严格：括号不配对直接抛错，不做容错式"尽量解析"——读错的网表
    比读不出来更危险。
    """
    stack: list[list] = [[]]
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            new: list = []
            stack[-1].append(new)
            stack.append(new)
            i += 1
        elif c == ")":
            if len(stack) == 1:
                raise ValueError(f"多余的右括号，位置 {i}")
            stack.pop()
            i += 1
        elif c == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    i += 1
                    break
                buf.append(ch)
                i += 1
            stack[-1].append("".join(buf))
        else:
            start = i
            while i < n and text[i] not in " \t\r\n()":
                i += 1
            stack[-1].append(text[start:i])
    if len(stack) != 1:
        raise ValueError("括号不配对：还有未闭合的列表")
    if len(stack[0]) != 1:
        raise ValueError("顶层应当恰好有一个表达式")
    return stack[0][0]


def children(node: Any, key: str) -> list:
    """取出所有以 key 开头的子表达式（key 可能重复，也可能没有）。"""
    if not isinstance(node, list):
        return []
    out = []
    for item in node:
        if isinstance(item, list) and item and item[0] == key:
            out.append(item)
    return out


def child(node: Any, key: str) -> list | None:
    items = children(node, key)
    return items[0] if items else None


def find_property(node: list, name: str) -> str | None:
    for prop in children(node, "property"):
        if len(prop) >= 3 and prop[1] == name:
            return prop[2]
    return None


# ------------------------------------------------------------------ 模型

@dataclass
class PinDef:
    number: str
    name: str
    x: float          # 符号坐标系（Y 向上）
    y: float
    angle: float
    length: float
    unit: int


@dataclass
class SymbolInst:
    lib_id: str
    at: tuple[float, float]
    angle: float
    mirror: str | None
    unit: int
    reference: str
    value: str
    footprint: str | None
    in_bom: bool
    uuid: str
    pins: list[PinDef] = field(default_factory=list)


@dataclass
class Wire:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass
class NetLabel:
    name: str
    x: float
    y: float
    kind: str  # label / global_label / hierarchical_label


@dataclass
class Schematic:
    path: Path
    sha256: str
    symbols: list[SymbolInst]
    wires: list[Wire]
    junctions: list[tuple[float, float]]
    no_connects: list[tuple[float, float]]
    labels: list[NetLabel]
    lib_pins: dict[str, list[PinDef]]
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ 读取

def _unit_of(node: list) -> int:
    u = child(node, "unit")
    if u and len(u) > 1:
        try:
            return int(u[1])
        except ValueError:
            return 0
    return 0


def _parse_lib_pins(lib_symbols: list) -> dict[str, list[PinDef]]:
    out: dict[str, list[PinDef]] = {}
    for sym in children(lib_symbols, "symbol"):
        if len(sym) < 2 or not isinstance(sym[1], str):
            continue
        name = sym[1]
        raw_pins: list[PinDef] = []
        # 单元子符号形如 "NAME_1_1"；父符号与子符号都收集，按 unit 编号去重。
        for sub in children(sym, "symbol"):
            for pin in children(sub, "pin"):
                raw_pins.append(_pin_from_node(pin, _unit_of(sub)))
        for pin in children(sym, "pin"):
            raw_pins.append(_pin_from_node(pin, 0))
        if raw_pins:
            out[name] = raw_pins
    return out


def _pin_from_node(pin: list, unit: int) -> PinDef:
    at = child(pin, "at") or ["at", "0", "0", "0"]
    length = child(pin, "length") or ["length", "0"]
    name_node = child(pin, "name")
    number_node = child(pin, "number")
    return PinDef(
        number=str(number_node[1]) if number_node and len(number_node) > 1 else "",
        name=str(name_node[1]) if name_node and len(name_node) > 1 else "",
        x=float(at[1]), y=float(at[2]), angle=float(at[3]) if len(at) > 3 else 0.0,
        length=float(length[1]) if len(length) > 1 else 0.0,
        unit=unit,
    )


def load_schematic(path: Path) -> Schematic:
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    root = parse_sexpr(text)
    if not (isinstance(root, list) and root and root[0] == "kicad_sch"):
        raise ValueError("不是 KiCad 原理图：顶层不是 kicad_sch")

    lib_symbols = child(root, "lib_symbols")
    lib_pins = _parse_lib_pins(lib_symbols) if lib_symbols else {}

    symbols: list[SymbolInst] = []
    for sym in children(root, "symbol"):
        lib_id_node = child(sym, "lib_id")
        if not lib_id_node or len(lib_id_node) < 2:
            continue
        at = child(sym, "at") or ["at", "0", "0", "0"]
        mirror = child(sym, "mirror")
        inst = SymbolInst(
            lib_id=lib_id_node[1],
            at=(float(at[1]), float(at[2])),
            angle=float(at[3]) if len(at) > 3 else 0.0,
            mirror=mirror[1] if mirror and len(mirror) > 1 else None,
            unit=_unit_of(sym),
            reference=find_property(sym, "Reference") or "",
            value=find_property(sym, "Value") or "",
            footprint=find_property(sym, "Footprint"),
            in_bom=(child(sym, "in_bom") or ["", "yes"])[1] == "yes",
            uuid=(child(sym, "uuid") or ["", ""])[1] if child(sym, "uuid") else "",
        )
        # 引脚定义按 lib_id 名查：KiCad 里 lib_symbols 的键与 lib_id 一致。
        inst.pins = list(lib_pins.get(inst.lib_id, []))
        symbols.append(inst)

    wires: list[Wire] = []
    for w in children(root, "wire"):
        pts = child(w, "pts")
        if not pts:
            continue
        xy = children(pts, "xy")
        if len(xy) == 2:
            wires.append(Wire(float(xy[0][1]), float(xy[0][2]), float(xy[1][1]), float(xy[1][2])))

    junctions = [tuple(float(v) for v in (child(j, "at")[1:3])) for j in children(root, "junction") if child(j, "at")]
    no_connects = [tuple(float(v) for v in (child(j, "at")[1:3])) for j in children(root, "no_connect") if child(j, "at")]

    labels: list[NetLabel] = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for lab in children(root, kind):
            at = child(lab, "at")
            if not at or len(lab) < 2:
                continue
            labels.append(NetLabel(name=str(lab[1]), x=float(at[1]), y=float(at[2]), kind=kind))

    return Schematic(path=path, sha256=hashlib.sha256(raw).hexdigest(), symbols=symbols,
                     wires=wires, junctions=junctions, no_connects=no_connects,
                     labels=labels, lib_pins=lib_pins)


# ------------------------------------------------------------------ 变换

def pin_point(inst: SymbolInst, pin: PinDef, ext: float = 0.0) -> tuple[float, float]:
    """把引脚在符号坐标里的位置变换到图纸坐标。

    KiCad 的符号几何 Y 向上，图纸 Y 向下；实例旋转是逆时针角度。

    不同作者画的符号，"电气连接点"落在哪里并不一致：有的正好在 (at)，有的在
    (at) 沿引脚方向再走半个 length。硬编码任何一种都会在下一份原理图上错位，
    所以 ext 由 calibrate_ext() 用连接标记实测决定，而不是猜。
    """
    a0 = math.radians(pin.angle)
    x = pin.x + pin.length * ext * math.cos(a0)
    y = pin.y + pin.length * ext * math.sin(a0)
    if inst.mirror == "x":
        y = -y
    elif inst.mirror == "y":
        x = -x
    a = math.radians(inst.angle)
    xr = x * math.cos(a) - y * math.sin(a)
    yr = x * math.sin(a) + y * math.cos(a)
    return (round(inst.at[0] + xr, 4), round(inst.at[1] - yr, 4))


def _point_on_segment(px: float, py: float, w: Wire, tol: float = 1e-6) -> bool:
    # 共线检查 + 落在外接矩形内（够用：KiCad 导线都是正交或 45 度）
    cross = (w.x2 - w.x1) * (py - w.y1) - (w.y2 - w.y1) * (px - w.x1)
    if abs(cross) > tol * max(1.0, abs(w.x2 - w.x1) + abs(w.y2 - w.y1)):
        return False
    return (min(w.x1, w.x2) - tol <= px <= max(w.x1, w.x2) + tol
            and min(w.y1, w.y2) - tol <= py <= max(w.y1, w.y2) + tol)


#: 引脚连接点相对 (at) 的候选偏移，单位是引脚长度。用连接标记实测选一个。
EXT_CANDIDATES = (0.0, 0.5, -0.5, 1.0, -1.0)


def connection_marks(sch: Schematic) -> set[tuple[float, float]]:
    """图上所有"导线/标签/结点/NC 一定会落点"的位置，用来校准引脚连接点。"""
    marks: set[tuple[float, float]] = set()
    for x, y in sch.no_connects:
        marks.add((round(x, 3), round(y, 3)))
    for x, y in sch.junctions:
        marks.add((round(x, 3), round(y, 3)))
    for lab in sch.labels:
        marks.add((round(lab.x, 3), round(lab.y, 3)))
    for w in sch.wires:
        marks.add((round(w.x1, 3), round(w.y1, 3)))
        marks.add((round(w.x2, 3), round(w.y2, 3)))
    return marks


def calibrate_ext(inst: SymbolInst, marks: set[tuple[float, float]]) -> tuple[float, int]:
    """给一个符号实例挑出连接点偏移量：命中标记最多的那个胜出。

    返回 (ext, 命中数)。一个都不命中时退回 0.0 —— 不乱猜。
    """
    if not inst.pins or not marks:
        return 0.0, 0
    best_ext, best_hits = 0.0, 0
    for ext in EXT_CANDIDATES:
        hits = 0
        for pin in inst.pins:
            pt = pin_point(inst, pin, ext)
            if (round(pt[0], 3), round(pt[1], 3)) in marks:
                hits += 1
        if hits > best_hits:
            best_ext, best_hits = ext, hits
    return best_ext, best_hits


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}

    def find(self, a: Any) -> Any:
        self.parent.setdefault(a, a)
        root = a
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[a] != root:
            self.parent[a], a = root, self.parent[a]
        return root

    def union(self, a: Any, b: Any) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


# ------------------------------------------------------------------ 求网络

def resolve_nets(sch: Schematic) -> tuple[dict[tuple[str, str], str], dict[str, Any]]:
    """返回 {(reference, pin_number): net_name} 以及统计信息。"""
    uf = UnionFind()

    def key(pt: tuple[float, float]) -> tuple[float, float]:
        return (round(pt[0], 3), round(pt[1], 3))

    for w in sch.wires:
        uf.union(key((w.x1, w.y1)), key((w.x2, w.y2)))

    # 导线上的任意接触点：引脚、标签、结点。逐点找包含它的导线并并入。
    anchors: list[tuple[float, float]] = []
    for j in sch.junctions:
        anchors.append(j)
    for lab in sch.labels:
        anchors.append((lab.x, lab.y))

    marks = connection_marks(sch)
    calibration: list[dict[str, Any]] = []
    pin_points: dict[tuple[str, str], tuple[float, float]] = {}
    for inst in sch.symbols:
        ext, hits = calibrate_ext(inst, marks)
        if inst.pins:
            calibration.append({"reference": inst.reference, "lib_id": inst.lib_id,
                                "ext": ext, "hits": hits, "pins": len(inst.pins)})
        for pin in inst.pins:
            pt = pin_point(inst, pin, ext)
            pin_points[(inst.reference, pin.number)] = pt
            anchors.append(pt)

    for px, py in anchors:
        k = key((px, py))
        uf.find(k)
        for w in sch.wires:
            if _point_on_segment(px, py, w):
                uf.union(k, key((w.x1, w.y1)))

    # 网络名：同一连通分量里的标签 + 电源符号的 Value
    comp_labels: dict[Any, set[str]] = {}
    for lab in sch.labels:
        comp_labels.setdefault(uf.find(key((lab.x, lab.y))), set()).add(lab.name)

    power_names: dict[Any, str] = {}
    for inst in sch.symbols:
        if not inst.lib_id.startswith("power:"):
            continue
        ext, _ = calibrate_ext(inst, marks)
        for pin in inst.pins:
            pt = pin_point(inst, pin, ext)
            power_names.setdefault(uf.find(key(pt)), inst.value)

    nets: dict[tuple[str, str], str] = {}
    stats = {"wires": len(sch.wires), "labels": len(sch.labels), "nets": 0, "unnamed": 0}
    named: set[Any] = set()
    for ref_pin, pt in pin_points.items():
        root = uf.find(key(pt))
        names = comp_labels.get(root)
        if names:
            net = sorted(names)[0]
            named.add(root)
        elif root in power_names:
            net = power_names[root]
            named.add(root)
        else:
            net = ""
            stats["unnamed"] += 1
        nets[ref_pin] = net
    stats["nets"] = len({uf.find(key(pt)) for pt in pin_points.values()})
    stats["calibration"] = calibration
    return nets, stats


# ------------------------------------------------------------------ 事实提取

def extract_facts(sch: Schematic, nets: dict[tuple[str, str], str], mcu_ref: str | None) -> dict[str, Any]:
    # 主控：优先用参数指定，否则取 reference 形如 U* 且 Value 里带 STM32 的
    mcu = None
    for inst in sch.symbols:
        if mcu_ref and inst.reference == mcu_ref:
            mcu = inst
            break
        if mcu_ref is None and inst.reference.startswith("U") and "STM32" in inst.value.upper():
            mcu = inst
            break

    facts: dict[str, Any] = {
        "source": {
            "file": str(sch.path.relative_to(REPO)) if REPO in sch.path.parents else str(sch.path),
            "format": "kicad_sch",
            "sha256": sch.sha256,
        },
        "mcu": None,
        "crystals": [],
        "stats": {},
        "warnings": list(sch.warnings),
    }

    if mcu is None:
        facts["warnings"].append("没有找到主控符号（可用 --mcu 指定 reference）")
        return facts

    pins_out = []
    for pin in mcu.pins:
        net = nets.get((mcu.reference, pin.number), "")
        pins_out.append({
            "number": pin.number,
            "name": pin.name,
            "net": net or None,
            "unit": pin.unit,
        })
    facts["mcu"] = {
        "reference": mcu.reference,
        "value": mcu.value,
        "lib_id": mcu.lib_id,
        "footprint": mcu.footprint,
        "at": list(mcu.at),
        "angle": mcu.angle,
        "mirror": mcu.mirror,
        "pins": sorted(pins_out, key=lambda p: int(p["number"]) if p["number"].isdigit() else 10**6),
    }

    # 晶振：value 里带 MHz 的符号
    for inst in sch.symbols:
        v = (inst.value or "").upper().replace(" ", "")
        if "MHZ" in v and inst.reference.upper().startswith(("Y", "X")):
            facts["crystals"].append({
                "reference": inst.reference,
                "value": inst.value,
                "nets": sorted({nets.get((inst.reference, p.number), "") for p in inst.pins} - {""}),
            })

    stats = {}
    for pin in pins_out:
        net = pin["net"]
        if net:
            stats[net] = stats.get(net, 0) + 1
    facts["stats"] = {"pins": len(pins_out), "named_pins": sum(1 for p in pins_out if p["net"])}
    return facts


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把 KiCad 原理图读成 design.json")
    ap.add_argument("--sch", required=True, help=".kicad_sch 路径")
    ap.add_argument("--out", required=True, help="输出 design.json 路径")
    ap.add_argument("--mcu", default=None, help="主控 reference，如 U2")
    args = ap.parse_args(argv)

    path = Path(args.sch).expanduser().resolve()
    if not path.is_file():
        print(f"文件不存在：{path}", file=sys.stderr)
        return 1

    sch = load_schematic(path)
    nets, stats = resolve_nets(sch)
    facts = extract_facts(sch, nets, args.mcu)
    facts["net_stats"] = stats

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    mcu = facts["mcu"]
    if mcu:
        print(f"[OK] 主控 {mcu['reference']} = {mcu['value']}  引脚 {len(mcu['pins'])} 个")
        print(f"     已连网络的引脚 {facts['stats']['named_pins']} / {facts['stats']['pins']}")
        for p in mcu["pins"][:6]:
            print(f"       {p['number']:>3} {p['name']:<8} -> {p['net']}")
    else:
        print("[!] 没找到主控")
    for w in facts["warnings"]:
        print(f"     ! {w}")
    print(f"     -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
