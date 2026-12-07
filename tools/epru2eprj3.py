#!/usr/bin/env python3
"""epru2eprj3 —— 把云端记录流 .epru 还原成 eprj3 本地文件夹工程。

依据（实测来源见 docs/FORMAT-NOTES.md）：
  - 云端 .epru 是**一条记录流**，所有文档依次追加：`{外壳}||{载荷}|` 一行一条。
  - eprj3 本地文件夹工程是唯一面向外部可读的载体，坐标按 **Y 向上**；
    云端按 **Y 向下**。所以写本地文件 = 把 y 取反 + 给该行打上 `up`。
  - 翻转是 **（文档类型, 图元类型）双键**：只有原理图族（SCH / SCH_PAGE /
    SIM_SCH / SIMULATION / SYMBOL）参与；FOOTPRINT / DEVICE / BLOB / PCB 整段透传。
  - eprj3 **没有独立的工程库**：SYMBOL / FOOTPRINT / DEVICE / BLOB / FONT
    **内嵌在引用它们的文件里**（一个 .esch2 / .epcb2 可以含多个 DOCHEAD 文档）。
    未被任何文件引用的库数据，按规范在导入时被忽略。
  - 漏翻或翻错**不会报错，只会画错**。所以验收不是"跑通了"，而是 --selftest：
    逐行断言「输出 == 输入，只有表内字段被取反、只有表内行多了 up」。

本工具不猜的：
  - 不生成 .ecfg / .evar（云端记录流里没有对应文档），只在报告里点名缺哪几份。
  - 不编造内容字段；META.source 缺失时补空串（官方示例里该字段恒为 ""），
    并在报告 normalized 里逐条列出补了什么。

用法：
    python tools/epru2eprj3.py --epru X.epru --out runs/eprj3/EPOCH-20 --name EPOCH-20 --selftest
    python tools/epru2eprj3.py --epru X.epru --out ... --validate   # 调 lceda-pro format validate
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

LCEDA_PRO = Path("D:/lceda-pro/lceda-pro.exe")

SCHEMATIC_DOC_TYPES = {"SCH", "SCH_PAGE", "SIM_SCH", "SIMULATION", "SYMBOL"}
#: 内嵌进宿主文件的库文档类型（不落独立文件）。
LIB_DOC_TYPES = {"SYMBOL", "FOOTPRINT", "DEVICE", "BLOB", "FONT"}

SCALAR_FLIP: dict[str, tuple[str, ...]] = {
    "ATTR": ("y",),
    "TEXT": ("y",),
    "PIN": ("y",),
    "COMPONENT": ("y",),
    "CANVAS": ("originY",),
    "LINE": ("startY", "endY"),
    "ARC": ("startY", "referY", "endY"),
    "OBJ": ("startY",),
    "TABLE": ("startY",),
    "CIRCLE": ("centerY",),
    "ELLIPSE": ("centerY",),
    "RECT": ("dotY1", "dotY2"),
    "MASK_REGION": ("dotY1", "dotY2"),
    "BUSENTRY": ("pointY",),
}
NESTED_TEXT_FLIP = {"CIRCLE", "ELLIPSE", "RECT"}
POINT_ARRAY_FLIP = {"POLY"}
CONTROL_ARRAY_FLIP = {"BEZIER"}
BUS_ENTRY_FLIP = {"BUS"}

PASS_THROUGH = {
    "META", "GROUP", "WIRE", "PART", "NG_SETTING", "ELE_PLACEHOLDER",
    "DOCHEAD", "DELETE_DOC",
}

DOC_FILE_ROUTE: dict[str, tuple[str, str]] = {
    "SCH_PAGE": ("sch", ".esch2"),
    "PCB": ("pcb", ".epcb2"),
    "PANEL": ("panel", ".epan2"),
}

ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
HEX_TOKEN = re.compile(r"[0-9a-fA-F]{16,64}")


# ---------------------------------------------------------------- 记录流

@dataclass
class Record:
    head_raw: str
    payload_raw: str
    head: dict
    payload: Any
    doc_uuid: str = ""
    doc_type: str = ""


@dataclass
class Document:
    uuid: str
    doc_type: str
    records: list[Record] = field(default_factory=list)
    head_count: int = 0

    @property
    def meta(self) -> dict:
        for r in self.records:
            if r.head.get("type") == "META" and isinstance(r.payload, dict):
                return r.payload
        return {}

    @property
    def title(self) -> str:
        return str(self.meta.get("title") or "")


def parse_stream(text: str) -> tuple[list[Document], list[str]]:
    """按 (docType, uuid) 归并文档；重复 DOCHEAD 只保留第一条。

    .epru 里同一份文档的 DOCHEAD 会重复出现（外壳 ticket 不同）。
    直接按 DOCHEAD 切段会切出「只有 DOCHEAD、没有 META」的空段，
    format validate 会报一堆 COMPANION_MISSING —— 这里按 uuid 归并即可消除。
    """
    docs: "OrderedDict[tuple[str, str], Document]" = OrderedDict()
    problems: list[str] = []
    current: Document | None = None

    for lineno, line in enumerate(text.split("\n"), 1):
        s = line.strip()
        if not s:
            continue
        if s.endswith("|"):
            s = s[:-1]
        sep = s.find("||")
        if sep < 0:
            problems.append(f"第 {lineno} 行没有 || 分隔符，已跳过")
            continue
        head_raw, payload_raw = s[:sep], s[sep + 2:]
        try:
            head = json.loads(head_raw)
        except ValueError as exc:
            problems.append(f"第 {lineno} 行外壳不是合法 JSON（{exc}），已跳过")
            continue
        try:
            payload = json.loads(payload_raw) if payload_raw else ""
        except ValueError:
            payload = payload_raw

        rtype = head.get("type")
        if rtype == "DOCHEAD":
            if not isinstance(payload, dict) or "docType" not in payload:
                problems.append(f"第 {lineno} 行 DOCHEAD 缺少 docType，已跳过")
                continue
            doc_type = str(payload["docType"])
            doc_uuid = str(payload.get("uuid") or "")
            if not doc_uuid:
                problems.append(f"第 {lineno} 行 DOCHEAD 缺少 uuid，已跳过")
                continue
            key = (doc_type, doc_uuid)
            current = docs.get(key)
            if current is None:
                current = Document(uuid=doc_uuid, doc_type=doc_type)
                docs[key] = current
            current.head_count += 1
            if current.head_count > 1:
                continue
            current.records.append(Record(head_raw, payload_raw, head, payload, doc_uuid, doc_type))
            continue

        if current is None:
            problems.append(f"第 {lineno} 行在任何 DOCHEAD 之前（type={rtype}），已跳过")
            continue
        current.records.append(Record(head_raw, payload_raw, head, payload, current.uuid, current.doc_type))

    return list(docs.values()), problems


# ---------------------------------------------------------------- 规范化

def dedupe_exact(docs: list[Document]) -> int:
    """丢掉**完全重复**的原子行（同 type、同 id、同载荷）。

    .epru 是追加式日志，同一行会被重复追加。只去内容完全相同的副本：
    载荷只要有一点不同就原样保留，不替数据裁决谁该赢。
    """
    removed = 0
    for d in docs:
        seen: set[tuple] = set()
        kept: list[Record] = []
        for rec in d.records:
            rid = rec.head.get("id")
            if rid is None:
                kept.append(rec)
                continue
            sig = (rec.head.get("type"), rid, rec.payload_raw)
            if sig in seen:
                removed += 1
                continue
            seen.add(sig)
            kept.append(rec)
        d.records = kept
    return removed


def normalize_metas(docs: list[Document], fill_source: bool) -> list[dict]:
    """补 META.source 空串（官方示例该字段恒为 ""）。逐条登记，不静默改。"""
    if not fill_source:
        return []
    fixed: list[dict] = []
    for d in docs:
        for rec in d.records:
            if rec.head.get("type") != "META" or not isinstance(rec.payload, dict):
                continue
            if "source" in rec.payload:
                continue
            rec.payload["source"] = ""
            rec.payload_raw = json.dumps(rec.payload, ensure_ascii=False, separators=(",", ":"))
            fixed.append({"docType": d.doc_type, "uuid": d.uuid, "field": "source", "value": ""})
            break
    return fixed


# ---------------------------------------------------------------- Y 翻转

def _neg(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return 0 if v == 0 else -v
    return v


def _flip_scalar(p: Any, key: str) -> None:
    if isinstance(p, dict) and key in p:
        p[key] = _neg(p[key])


def flip_payload(payload: dict, el_type: str) -> bool:
    known = (el_type in SCALAR_FLIP or el_type in POINT_ARRAY_FLIP
             or el_type in CONTROL_ARRAY_FLIP or el_type in BUS_ENTRY_FLIP)
    if not known:
        return False
    for key in SCALAR_FLIP.get(el_type, ()):
        _flip_scalar(payload, key)
    if el_type in NESTED_TEXT_FLIP:
        t = payload.get("text")
        if isinstance(t, dict) and "y" in t:
            t["y"] = _neg(t["y"])
    if el_type in POINT_ARRAY_FLIP:
        for pt in payload.get("points") or []:
            _flip_scalar(pt, "y")
    if el_type in CONTROL_ARRAY_FLIP:
        arr = payload.get("controls")
        if isinstance(arr, list):
            for i in range(1, len(arr), 2):
                arr[i] = _neg(arr[i])
    if el_type in BUS_ENTRY_FLIP:
        entries = payload.get("busEntry")
        if isinstance(entries, dict):
            for ent in entries.values():
                _flip_scalar(ent, "pointY")
    return True


def transform_document(doc: Document, mode: str = "up") -> tuple[list[Record], dict]:
    """mode: up = 取反并打 up；negate = 只取反；off = 原样不翻。"""
    out: list[Record] = []
    stats = Counter()
    schematic = doc.doc_type in SCHEMATIC_DOC_TYPES

    for rec in doc.records:
        rtype = rec.head.get("type")
        if not schematic or mode == "off" or rtype in PASS_THROUGH or not isinstance(rec.payload, dict):
            out.append(rec)
            stats["passthrough"] += 1
            continue

        payload = json.loads(json.dumps(rec.payload))
        if flip_payload(payload, rtype):
            if mode == "up":
                payload["up"] = "up"
            stats["flipped"] += 1
            out.append(Record(rec.head_raw,
                              json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                              rec.head, payload, doc.uuid, doc.doc_type))
        else:
            stats["unknown_" + str(rtype)] += 1
            out.append(rec)
    return out, dict(stats)


def render(records: Iterable[Record]) -> str:
    lines = []
    for r in records:
        payload = r.payload_raw if r.payload_raw else ""
        if isinstance(r.payload, str) and r.payload == "":
            payload = '""'
        lines.append(f"{r.head_raw}||{payload}|")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 引用闭包

def build_ref_lookup(docs: list[Document]) -> dict[str, Document]:
    """引用解析表：文档 uuid 与**记录 id** 都能反查到自己所属的文档。

    两种引用都真实存在：
      - 文档级：ATTR 的 SYMBOL / DEVICE 库文档，存的是目标文档 uuid；
      - 记录级：OBJ.content 的 `blob:<sha256>` 引用 BLOB 文档里**某条记录**的 id，
        而 BLOB / FONT 是常量文档（uuid 就是 "BLOB" / "FONT"），靠文档 uuid 永远查不到。
    """
    lut: dict[str, Document] = {}
    for d in docs:
        if d.doc_type not in LIB_DOC_TYPES:
            continue
        lut.setdefault(d.uuid.lower(), d)
        for rec in d.records:
            rid = rec.head.get("id")
            if isinstance(rid, str) and HEX_TOKEN.fullmatch(rid):
                lut.setdefault(rid.lower(), d)
    return lut


def references(doc: Document, lookup: dict[str, Document]) -> set[str]:
    """扫本文档载荷里出现的 uuid / 记录 id，映射成被引用的库文档 uuid。"""
    found: set[str] = set()
    for rec in doc.records:
        for tok in HEX_TOKEN.findall(rec.payload_raw or ""):
            target = lookup.get(tok.lower())
            if target is not None and target.uuid != doc.uuid:
                found.add(target.uuid)
    return found


def embed_closure(doc: Document, docs_by_uuid: dict[str, Document],
                  lookup: dict[str, Document], allowed: set[str]) -> list[Document]:
    """按引用关系收集要内嵌进本文件的库文档（传递闭包）。

    `allowed` 限定能进这个宿主的文档类型。原理图文件不能带 FOOTPRINT、
    PCB 文件不能带 SYMBOL —— DEVICE 同时引用两者，不加限制会把封装拖进 .esch2。
    """
    out: list[Document] = []
    seen: set[str] = {doc.uuid}
    queue = deque(references(doc, lookup))
    while queue:
        u = queue.popleft()
        if u in seen:
            continue
        seen.add(u)
        target = docs_by_uuid.get(u)
        if target is None or target.doc_type not in allowed:
            continue
        out.append(target)
        queue.extend(references(target, lookup) - seen)
    return out


# ---------------------------------------------------------------- 索引

def sibling_title(epru: Path) -> str:
    """.epro2 解包目录里通常带 project2.json，工程名在那里（避免自己瞎起名）。"""
    p = epru.parent / "project2.json"
    if not p.is_file():
        return ""
    try:
        return str(json.loads(p.read_text(encoding="utf-8")).get("title") or "").strip()
    except (OSError, ValueError):
        return ""


def safe_name(name: str, fallback: str) -> str:
    cleaned = ILLEGAL.sub("_", name or "").strip().strip(".")
    return cleaned or fallback


def ts_to_str(ms: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def build_index(name: str, docs: list[Document], warnings: list[str]) -> dict:
    profile: dict[str, dict] = {
        "boards": {}, "schematics": {}, "sheets": {}, "pcbs": {}, "panels": {},
        "blockSymbols": {}, "owner": {"uuid": ""},
        "simSchematics": {}, "simulations": {},
    }
    by_uuid = {d.uuid: d for d in docs}

    def common(d: Document) -> dict:
        m = d.meta
        return {"source": m.get("source", ""), "version": str(m.get("version", "") or ""),
                "updateTime": m.get("updateTime", 0) or 0}

    for d in docs:
        m = d.meta
        if d.doc_type == "BOARD":
            profile["boards"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""),
                                         "zIndex": m.get("zIndex")}
        elif d.doc_type == "SCH":
            profile["schematics"][d.uuid] = {"uuid": d.uuid, "name": m.get("title", ""),
                                             "board": m.get("board", ""), **common(d)}
        elif d.doc_type == "SCH_PAGE":
            profile["sheets"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""),
                                         "schematic_uuid": m.get("schematic", ""),
                                         "zIndex": m.get("zIndex"), **common(d)}
        elif d.doc_type == "PCB":
            profile["pcbs"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""),
                                       "board": m.get("board", ""),
                                       "parent_uuid": m.get("parent", ""), **common(d)}
        elif d.doc_type == "PANEL":
            profile["panels"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""),
                                         "zIndex": m.get("zIndex")}
        elif d.doc_type == "SIM_SCH":
            profile["simSchematics"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""), **common(d)}
        elif d.doc_type == "SIMULATION":
            profile["simulations"][d.uuid] = {"uuid": d.uuid, "title": m.get("title", ""),
                                              "simSchematic": m.get("simSchematic", ""),
                                              "docType": m.get("docType"), "zIndex": m.get("zIndex"),
                                              **common(d)}

    head = next((d.records[0].payload for d in docs if d.records), {})
    owner = ""
    if isinstance(head, dict) and isinstance(head.get("user"), dict):
        owner = str(head["user"].get("uuid") or "")
    profile["owner"]["uuid"] = owner

    if not profile["boards"]:
        warnings.append("没有 BOARD 文档：索引 profile.boards 为空")
    for d in docs:
        if d.doc_type == "SCH_PAGE":
            s = str(d.meta.get("schematic") or "")
            if s and s not in by_uuid:
                warnings.append(f"图页 {d.uuid} 指向不存在的原理图 {s}")

    updated = ts_to_str(head.get("updateTime") if isinstance(head, dict) else None)
    return {
        "name": name, "owner_uuid": owner, "creator_uuid": owner,
        "created_at": updated, "updated_at": updated, "modifier_uuid": owner,
        "content": "", "archive": False, "cbb_project": 0, "thumb": "",
        "ticket": 1, "g_ticket": 1, "boards": [], "block_symbol_attrs_groups": {},
        "default_sheet": "", "branch_uuid": "", "pcb_count": 0, "format": "folder",
        "profile": profile, "config": {"defaultSheet": "", "settings": {}},
    }


def route_documents(docs: list[Document], root: Path, warnings: list[str]) -> list[tuple[Document, Path]]:
    """分配落盘路径。重名只在**本次集合内**判定，不看磁盘（输出目录会被先清空）。"""
    by_uuid = {d.uuid: d for d in docs}
    routes: list[tuple[Document, Path]] = []
    used: set[Path] = set()
    for d in docs:
        if d.doc_type not in DOC_FILE_ROUTE:
            continue
        subdir, ext = DOC_FILE_ROUTE[d.doc_type]
        title = safe_name(d.title, d.uuid)
        if d.doc_type == "SCH_PAGE":
            sch_uuid = str(d.meta.get("schematic") or "")
            parent = by_uuid.get(sch_uuid)
            if parent is None:
                folder = f"Schematic_{d.uuid[:8]}"
                warnings.append(f"图页 {d.uuid[:8]}（{title}）找不到所属原理图，落到 {folder}/")
            else:
                folder = safe_name(parent.title, parent.uuid)
            path = root / "sch" / folder / f"{title}{ext}"
        else:
            path = root / subdir / f"{title}{ext}"
        if path in used:
            warnings.append(f"目标文件重名，已加 uuid 后缀：{path.name}")
            path = path.with_name(f"{path.stem}_{d.uuid[:8]}{path.suffix}")
        used.add(path)
        routes.append((d, path))
    return routes


# ---------------------------------------------------------------- 自检

def selftest_document(doc: Document, out_records: list[Record], expect_up: bool = True) -> list[str]:
    problems: list[str] = []
    if len(out_records) != len(doc.records):
        return [f"{doc.doc_type}/{doc.uuid}: 记录条数变了 {len(doc.records)} → {len(out_records)}"]

    schematic = doc.doc_type in SCHEMATIC_DOC_TYPES
    for i, (before, after) in enumerate(zip(doc.records, out_records)):
        if before.head_raw != after.head_raw:
            problems.append(f"第 {i} 行外壳被改动")
        if not isinstance(before.payload, dict):
            if before.payload_raw != after.payload_raw:
                problems.append(f"第 {i} 行非对象载荷被改动")
            continue
        b, a = before.payload, after.payload
        if not isinstance(a, dict):
            problems.append(f"第 {i} 行载荷变成非对象")
            continue

        el = before.head.get("type")
        for k in set(a) - (set(b) | {"up"}):
            problems.append(f"第 {i} 行（{el}）多出字段 {k}")
        for k in set(b) - set(a):
            problems.append(f"第 {i} 行（{el}）少了字段 {k}")

        flipped = schematic and el not in PASS_THROUGH and (
            el in SCALAR_FLIP or el in POINT_ARRAY_FLIP
            or el in CONTROL_ARRAY_FLIP or el in BUS_ENTRY_FLIP)
        if flipped and expect_up and a.get("up") != "up":
            problems.append(f"第 {i} 行（{el}）已翻转却没带 up")
        if not expect_up and "up" in a and "up" not in b:
            problems.append(f"第 {i} 行（{el}）不该带 up 却带了")
        if not flipped and "up" in a and "up" not in b:
            problems.append(f"第 {i} 行（{el}）未翻转却带了 up")

        for k in b:
            if k != "up":
                problems.extend(_diff(b[k], a.get(k), k, el, i))
    return problems


def _allowed_neg(el: str, path: str) -> bool:
    tail = path.rsplit(".", 1)[-1]
    if tail in SCALAR_FLIP.get(el, ()):
        return True
    if el in NESTED_TEXT_FLIP and path == "text.y":
        return True
    if el in POINT_ARRAY_FLIP and re.fullmatch(r"points\[\d+\]\.y", path):
        return True
    if el in CONTROL_ARRAY_FLIP:
        m = re.fullmatch(r"controls\[(\d+)\]", path)
        if m and int(m.group(1)) % 2 == 1:
            return True
    if el in BUS_ENTRY_FLIP and re.fullmatch(r"busEntry\..*\.pointY", path):
        return True
    return False


def _diff(b: Any, a: Any, path: str, el: str, idx: int) -> list[str]:
    out: list[str] = []
    if isinstance(b, dict) and isinstance(a, dict):
        if set(b) != set(a):
            out.append(f"第 {idx} 行（{el}）{path} 键集合变化")
        for k in b:
            if k in a:
                out.extend(_diff(b[k], a[k], f"{path}.{k}", el, idx))
        return out
    if isinstance(b, list) and isinstance(a, list):
        if len(b) != len(a):
            out.append(f"第 {idx} 行（{el}）{path} 长度变化")
            return out
        for i, (x, y) in enumerate(zip(b, a)):
            out.extend(_diff(x, y, f"{path}[{i}]", el, idx))
        return out
    if b == a:
        return out
    if _allowed_neg(el, path) and _neg(b) == a:
        return out
    out.append(f"第 {idx} 行（{el}）{path}: {b!r} → {a!r} 不是允许的取反")
    return out


# ---------------------------------------------------------------- 外部校验

def validate_files(paths: list[Path]) -> list[dict]:
    if not LCEDA_PRO.is_file():
        return [{"error": f"找不到 {LCEDA_PRO}，跳过外部校验"}]
    results = []
    for p in paths:
        try:
            cp = subprocess.run([str(LCEDA_PRO), "format", "validate", "--file", str(p)],
                                capture_output=True, text=True, timeout=180,
                                encoding="utf-8", errors="replace")
            raw = (cp.stdout or "").strip()
            try:
                data = json.loads(raw)
                d = data.get("value") or data.get("data") or data
                errs = []
                if isinstance(d, dict):
                    for prob in d.get("problems", []):
                        if prob.get("severity") == "error":
                            errs.append({"code": prob.get("code"), "field": prob.get("field"),
                                         "type": prob.get("type"), "message": prob.get("message")})
                results.append({"file": p.name,
                                "ok": d.get("ok") if isinstance(d, dict) else None,
                                "summary": d.get("summary", {}) if isinstance(d, dict) else {},
                                "docs": len(d.get("docs", [])) if isinstance(d, dict) else 0,
                                "errors": errs})
            except ValueError:
                results.append({"file": p.name, "raw": raw[:300]})
        except (OSError, subprocess.SubprocessError) as exc:
            results.append({"file": p.name, "error": str(exc)})
    return results


# ---------------------------------------------------------------- 主流程

def convert(epru: Path, out_root: Path, name: str, selftest: bool,
            do_validate: bool, fill_source: bool, flip_mode: str = "off") -> int:
    text = epru.read_text(encoding="utf-8", errors="replace")
    docs, problems = parse_stream(text)
    if not docs:
        print("[FAIL] 没有解析出任何文档", file=sys.stderr)
        return 2

    warnings: list[str] = []
    deduped = dedupe_exact(docs)
    normalized = normalize_metas(docs, fill_source)
    docs_by_uuid = {d.uuid: d for d in docs}
    lookup = build_ref_lookup(docs)

    stats = Counter()
    stats["deduped_atoms"] = deduped
    transformed: dict[str, list[Record]] = {}
    for d in docs:
        if d.head_count > 1:
            stats["merged_dup_dochead"] += d.head_count - 1
        recs, st = transform_document(d, flip_mode)
        transformed[d.uuid] = recs
        for k, v in st.items():
            stats[k] += v

    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    routes = route_documents(docs, out_root, warnings)
    index = build_index(name, docs, warnings)

    written: list[Path] = []
    sch_folders: set[Path] = set()
    embedded_counter: Counter = Counter()
    embedded_ids: set[str] = set()
    for doc, path in routes:
        # 宿主类型决定能内嵌哪些库文档：原理图不带封装，PCB 不带符号。
        if doc.doc_type in {"PCB", "FOOTPRINT"}:
            allowed = {"FOOTPRINT", "DEVICE", "BLOB", "FONT"}
        else:
            allowed = {"SYMBOL", "DEVICE", "BLOB", "FONT"}
        embedded = embed_closure(doc, docs_by_uuid, lookup, allowed)
        records = list(transformed[doc.uuid])
        for e in embedded:
            records.extend(transformed[e.uuid])
            embedded_counter[e.doc_type] += 1
            embedded_ids.add(e.uuid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(records), encoding="utf-8", newline="\n")
        written.append(path)
        if doc.doc_type == "SCH_PAGE":
            sch_folders.add(path.parent)

    # .evar：官方模板就是 0 字节空文件（不含任何数据），照写不改变任何语义。
    # .ecfg 不写：官方模板里是真实的 RULE 行（铜厚/线宽），套模板等于替用户定设计规则。
    for folder in sch_folders:
        evar = folder / f"{folder.name}.evar"
        if not evar.exists():
            evar.write_text("", encoding="utf-8", newline="\n")

    unreferenced = [{"docType": d.doc_type, "uuid": d.uuid, "title": d.title}
                    for d in docs if d.doc_type in LIB_DOC_TYPES and d.uuid not in embedded_ids]

    index_path = out_root / f"{name}.eprj3"
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")

    self_problems: list[str] = []
    if selftest:
        for d in docs:
            self_problems.extend(selftest_document(d, transformed[d.uuid], expect_up=(flip_mode == "up")))

    validation = validate_files(written) if do_validate else []
    gaps: Counter = Counter()
    for v in validation:
        for e in v.get("errors", []):
            gaps[f"{e.get('code')} / {e.get('field') or e.get('type') or '-'}"] += 1

    report = {
        "source": str(epru),
        "source_bytes": epru.stat().st_size,
        "output": str(out_root),
        "project_name": name,
        "records": len(text.splitlines()),
        "documents": len(docs),
        "doc_types": dict(Counter(d.doc_type for d in docs)),
        "stats": dict(stats),
        "written_files": [str(p.relative_to(out_root)) for p in written],
        "embedded": dict(embedded_counter),
        "unreferenced_lib_docs": unreferenced,
        "normalized": normalized,
        "missing": {
            "ecfg": "未生成：.ecfg 存的是 RULE 行（铜厚/线宽），模板套用等于替用户定设计规则",
        },
        "warnings": warnings + problems,
        "selftest": {"ran": selftest, "passed": selftest and not self_problems,
                     "problems": self_problems[:50]},
        "source_gaps": dict(gaps),
        "validate": validation,
    }
    (out_root / "reconstruct-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(f"文档 {len(docs)} 份 / 记录 {report['records']} 条 → {out_root}")
    print(f"  文件 {len(written)} 份；内嵌库文档 {dict(embedded_counter)}")
    print(f"  翻转 {stats.get('flipped', 0)} 行，透传 {stats.get('passthrough', 0)} 行，"
          f"合并重复 DOCHEAD {stats.get('merged_dup_dochead', 0)} 条，"
          f"去重原子 {stats.get('deduped_atoms', 0)} 条")
    print(f"  未被引用（按规范导入时忽略）{len(unreferenced)} 份；补 META.source {len(normalized)} 处")
    unknown = {k[8:]: v for k, v in stats.items() if k.startswith("unknown_")}
    if unknown:
        print(f"  [!] 原理图域未知图元类型（未翻转）：{unknown}")
    if selftest:
        print(f"  自检：{'PASS' if report['selftest']['passed'] else 'FAIL'}")
        for p in self_problems[:10]:
            print(f"    - {p}")
    if do_validate:
        bad = [v for v in validation if v.get("ok") is False]
        print(f"  外部校验：{len(validation) - len(bad)}/{len(validation)} 通过")
        for v in bad:
            print(f"    - {v.get('file')}: {v.get('summary')}")
        if gaps:
            print("  源数据缺口（不是翻转错误，未编造）：")
            for k, v in gaps.most_common():
                print(f"    - {k} × {v}")
    return 0 if (not selftest or report["selftest"]["passed"]) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把 .epru 记录流还原成 eprj3 本地文件夹工程")
    ap.add_argument("--epru", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default=None)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--no-fill-source", action="store_true",
                    help="不补 META.source 空串（默认补，并在报告里逐条登记）")
    ap.add_argument("--flip-mode", choices=["off", "up", "negate"], default="off",
                    help="off=不翻（实测：online 模式下客户端不做读取侧翻转，默认）；"
                         "up=按格式参考取反并打 up；negate=只取反")
    args = ap.parse_args(argv)

    epru = Path(args.epru).expanduser().resolve()
    if not epru.is_file():
        print(f"文件不存在：{epru}", file=sys.stderr)
        return 2
    out_root = Path(args.out).expanduser().resolve()
    name = args.name or sibling_title(epru) or out_root.name
    return convert(epru, out_root, name, args.selftest,
                   args.validate, not args.no_fill_source, args.flip_mode)


if __name__ == "__main__":
    sys.exit(main())
