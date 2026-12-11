#!/usr/bin/env python3
"""netlist_check —— 导出并对账两个 JLCEDA 工程的网表。

为什么需要它
------------
约束迁移门禁的判断依据是**引脚-网络映射**，不是画布渲染。判断"重建出来的 .eprj3 还能不能
用"的正确判据是网表等价，而不是截图相似——截图只能证明画得一样，网表才能证明**连得一样**。

两个子命令
----------
    # 1) 从一个已打开的客户端会话里导出网表（.enet）
    python tools/netlist_check.py export --session <sid> --out a.enet

    # 2) 对账两份网表
    python tools/netlist_check.py compare a.enet b.enet --json report.json

判定口径
--------
- `projectId` 必然不同（它由工程位置/名字派生），先剔除。
- **结构性差异**：元件集合、引脚集合、引脚→网络、器件身份字段（位号/器件/符号/封装）。
- **文本差异**：其余 props 取值（描述、厂商名之类）。
- **编码伪影**：一侧含 U+FFFD 替换符、另一侧是正常文本，且按通配匹配得上。

默认 PASS = 无结构性差异，且文本差异全部可归因为编码伪影。
加 `--strict` 则要求零差异。

退出码：0 PASS / 1 FAIL / 2 用法或 IO 错误。
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from pathlib import Path

LCEDA_PRO = Path("D:/lceda-pro/lceda-pro.exe")
JS_DIR = Path(__file__).resolve().parent / "eda_js"

#: 器件身份字段：这些不同意味着"不是同一个器件"，按结构性差异处理。
IDENTITY_PROPS = ("Designator", "Device", "Symbol", "Footprint", "Unique ID", "Supplier Part")
#: 必然不同的键（工程/实例 id 派生）。
DROP_KEYS = ("projectId",)


# ---------------------------------------------------------------- 读取

def load_netlist(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "components" not in data and "value" in data:
        data = json.loads(data["value"]["text"])      # 兼容直接存 CLI 信封的情况
    if not isinstance(data, dict) or "components" not in data:
        raise ValueError(f"{path} 不是 JLCEDA 网表：缺少 components")
    return data


def nets_of(nl: dict) -> set[str]:
    out = set()
    for comp in nl.get("components", {}).values():
        for pin in (comp.get("pinInfoMap") or {}).values():
            if isinstance(pin, dict):
                net = pin.get("net")
            else:
                net = pin
            out.add("" if net is None else str(net))
    return out


# ---------------------------------------------------------------- 比对

def _is_encoding_artifact(a: str, b: str) -> bool:
    """一侧含替换符、另一侧正常，且能按通配匹配上。

    连续 N 个 U+FFFD 可能对应原文字符串里任意长度的片段（UTF-8 坏几个字节就会吞掉
    若干字符），所以把每段替换符折叠成一个非贪婪通配再全串匹配。
    """
    if "\ufffd" not in a and "\ufffd" not in b:
        return False
    broken, clean = (a, b) if "\ufffd" in a else (b, a)
    parts = re.split("\ufffd+", broken)
    pattern = ".+?".join(re.escape(p) for p in parts)
    try:
        return re.fullmatch(pattern, clean) is not None
    except re.error:
        return False


def _classify(a: str, b: str) -> str:
    return "encoding_artifact" if _is_encoding_artifact(a, b) else "text"


def compare(a: dict, b: dict) -> dict:
    for d in (a, b):
        for k in DROP_KEYS:
            d.pop(k, None)

    ca, cb = a.get("components", {}), b.get("components", {})
    diffs: list[dict] = []

    def add(kind: str, path: str, av=None, bv=None, note: str = "") -> None:
        diffs.append({"kind": kind, "path": path, "a": av, "b": bv, "note": note})

    for cid in sorted(set(ca) - set(cb)):
        add("structural", f"components.{cid}", note="只在 A（原件）里有")
    for cid in sorted(set(cb) - set(ca)):
        add("structural", f"components.{cid}", note="只在 B（重建件）里有")

    pins_a = pins_b = 0
    for cid in sorted(set(ca) & set(cb)):
        pa, pb = ca[cid].get("props") or {}, cb[cid].get("props") or {}
        base = f"components.{cid}"

        for k in IDENTITY_PROPS:
            if str(pa.get(k)) != str(pb.get(k)):
                add("structural", f"{base}.props.{k}", pa.get(k), pb.get(k), "器件身份字段不同")
        for k in sorted(set(pa) | set(pb)):
            if k in IDENTITY_PROPS:
                continue
            if k not in pa or k not in pb:
                add("structural", f"{base}.props.{k}", pa.get(k), pb.get(k), "一侧缺该属性")
                continue
            if pa[k] != pb[k]:
                add(_classify(str(pa[k]), str(pb[k])), f"{base}.props.{k}", pa[k], pb[k])

        ma = {str(k): (v.get("net") if isinstance(v, dict) else v)
              for k, v in (ca[cid].get("pinInfoMap") or {}).items()}
        mb = {str(k): (v.get("net") if isinstance(v, dict) else v)
              for k, v in (cb[cid].get("pinInfoMap") or {}).items()}
        pins_a += len(ma)
        pins_b += len(mb)

        for pin in sorted(set(ma) - set(mb)):
            add("structural", f"{base}.pinInfoMap.{pin}", ma[pin], None, "B 缺该引脚")
        for pin in sorted(set(mb) - set(ma)):
            add("structural", f"{base}.pinInfoMap.{pin}", None, mb[pin], "A 缺该引脚")
        for pin in sorted(set(ma) & set(mb)):
            if str(ma[pin]) != str(mb[pin]):
                add("structural", f"{base}.pinInfoMap.{pin}.net", ma[pin], mb[pin], "引脚网络不同")

    na, nb = nets_of(a), nets_of(b)
    # 网络集合的增删不单独报：它是引脚级差异的派生结果，逐条再报一遍只会淹没真正的
    # 那条引脚差异。网络数量仍在报告头部的 nets.a / nets.b 里体现。

    counts = {"structural": 0, "text": 0, "encoding_artifact": 0}
    for d in diffs:
        counts[d["kind"]] += 1

    return {
        "components": {"a": len(ca), "b": len(cb)},
        "pins": {"a": pins_a, "b": pins_b},
        "nets": {"a": len(na), "b": len(nb)},
        "counts": counts,
        "diffs": diffs,
    }


def verdict(report: dict, strict: bool = False) -> str:
    c = report["counts"]
    if c["structural"]:
        return "FAIL"
    text_total = c["text"] + c["encoding_artifact"]
    if text_total == 0:
        return "PASS"
    if strict:
        return "FAIL"
    # 默认允许「全部文本差异都能归因为编码伪影」
    return "PASS" if c["encoding_artifact"] == text_total else "FAIL"


# ---------------------------------------------------------------- 导出

def run_cli(argv: list[str], timeout: int = 240) -> dict:
    cp = subprocess.run(argv, capture_output=True, timeout=timeout)
    raw = (cp.stdout or b"").decode("utf-8", errors="replace").strip()
    if not raw:
        raise RuntimeError(f"CLI 没有输出（stderr: {(cp.stderr or b'').decode('utf-8', 'replace')[:300]}）")
    env = json.loads(raw)
    if not env.get("ok"):
        raise RuntimeError(json.dumps(env.get("error"), ensure_ascii=False))
    return env["value"]


def cmd_export(args: argparse.Namespace) -> int:
    js = JS_DIR / "export_netlist.js"
    if not js.is_file():
        print(f"缺少 {js}", file=sys.stderr)
        return 2
    lceda = Path(args.lceda)
    if not lceda.is_file():
        print(f"找不到客户端：{lceda}", file=sys.stderr)
        return 2

    value = run_cli([str(lceda), "invoke", "--session", args.session,
                     "--code-file", str(js), "--timeout", str(args.timeout * 1000),
                     "--args", json.dumps({"type": args.type})], timeout=args.timeout + 30)
    data = base64.b64decode(value["b64"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"[OK] {value.get('name') or 'netlist'}  {len(data)} bytes -> {out}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    a_path, b_path = Path(args.a), Path(args.b)
    try:
        a, b = load_netlist(a_path), load_netlist(b_path)
    except (OSError, ValueError) as exc:
        print(f"[FAIL] 读取失败：{exc}", file=sys.stderr)
        return 2

    report = compare(a, b)
    report["verdict"] = verdict(report, args.strict)
    report["a"], report["b"] = str(a_path), str(b_path)

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")

    c = report["counts"]
    print(f"A {a_path.name}: 元件 {report['components']['a']} 引脚 {report['pins']['a']} 网络 {report['nets']['a']}")
    print(f"B {b_path.name}: 元件 {report['components']['b']} 引脚 {report['pins']['b']} 网络 {report['nets']['b']}")
    print(f"差异：结构 {c['structural']} / 文本 {c['text']}（其中编码伪影 {c['encoding_artifact']}）")
    for d in report["diffs"][:args.max_diffs]:
        print(f"  [{d['kind']}] {d['path']}: {d['a']!r} -> {d['b']!r} {d['note']}")
    if len(report["diffs"]) > args.max_diffs:
        print(f"  ... 另有 {len(report['diffs']) - args.max_diffs} 条")
    print(f"结论：{report['verdict']}")
    return 0 if report["verdict"] == "PASS" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导出并对账 JLCEDA 网表")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("export", help="从客户端会话导出网表")
    e.add_argument("--session", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--type", default="JLCEDA", choices=["JLCEDA", "Protel2", "EasyEDA"])
    e.add_argument("--lceda", default=str(LCEDA_PRO))
    e.add_argument("--timeout", type=int, default=180)
    e.set_defaults(func=cmd_export)

    c = sub.add_parser("compare", help="对账两份网表")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--json", default=None)
    c.add_argument("--strict", action="store_true", help="要求零差异（连文本差异也算失败）")
    c.add_argument("--max-diffs", type=int, default=20)
    c.set_defaults(func=cmd_compare)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
