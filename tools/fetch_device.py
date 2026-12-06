#!/usr/bin/env python3
"""fetch_device —— 从立创/EasyEDA 公开器件库拉取真实器件记录。

存在意义：项目禁止编造。器件身份（型号、封装、Flash/RAM 容量）必须来自
公开库的实际返回，而不是手打。这个工具就是那条唯一入口。

用法：
    python tools/fetch_device.py --code C12345 --out devices/stm32f407vgt6.json
    python tools/fetch_device.py --code C12345 --out devices/stm32f407vgt6.json --merge

--merge 只更新 identity / memory，保留文件里已有的 clock / can 等限制段。

只写它真的读到的东西。解析不出来的字段就留空并记 warning，绝不补默认值。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
API = "https://easyeda.com/api/products/{code}/components"
PAGE = "https://www.lcsc.com/product-detail/{code}.html"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Referer": "https://easyeda.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

FLASH_RE = re.compile(r"(\d+)\s*kb\s*flash", re.I)
RAM_RE = re.compile(r"(\d+)\s*kb\s*internal\s*ram", re.I)
PKG_RE = re.compile(r"(\d+)-pin\s*(LQFP|QFP|BGA|TSSOP|QFN|LGA|SOIC|DIP)\S*", re.I)


class FetchError(Exception):
    pass


def fetch(code: str, timeout: int = 25) -> dict:
    url = API.format(code=code)
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # 网络/HTTP/JSON 全归一类，报清楚就好
        raise FetchError(f"拉取 {code} 失败：{type(exc).__name__}: {exc}") from exc

    if not payload.get("success"):
        raise FetchError(f"接口返回 success=false：{code}")
    result = payload.get("result") or {}
    if not result.get("title"):
        raise FetchError(f"{code} 的返回里没有 title，无法确认器件身份")
    return result


def build_record(code: str, result: dict) -> dict:
    desc = result.get("description") or ""
    warnings: list[str] = []

    def grab(rx, what, scale=1):
        m = rx.search(desc)
        if not m:
            warnings.append(f"描述里找不到{what}，已留空")
            return None
        return int(m.group(1)) * scale

    flash_kb = grab(FLASH_RE, " Flash 容量")
    ram_kb = grab(RAM_RE, " RAM 容量")
    pkg = PKG_RE.search(desc)

    memory = {}
    if flash_kb is not None:
        memory["flash"] = {"size_bytes": flash_kb * 1024, "source": "library.description"}
    if ram_kb is not None:
        memory["ram_total"] = {"size_bytes": ram_kb * 1024, "source": "library.description"}

    return {
        "device": result["title"],
        "identity": {
            "lcsc": result.get("szlcsc", {}).get("number") or code,
            "title": result["title"],
            "description": desc,
            "package": (f"{pkg.group(1)}-pin {pkg.group(2).upper()}" if pkg else None),
            "vendor": "STMicroelectronics" if "STM32" in result["title"] else None,
            "source": API.format(code=code),
            "source_page": PAGE.format(code=code),
            "fetched_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        },
        **({"memory": memory} if memory else {}),
        **({"warnings": warnings} if warnings else {}),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从公开器件库拉取真实器件记录")
    ap.add_argument("--code", required=True, help="立创商城编号，如 C12345")
    ap.add_argument("--out", required=True, help="输出 device JSON 路径")
    ap.add_argument("--merge", action="store_true", help="保留已有 clock/can 段，只更新身份与容量")
    args = ap.parse_args(argv)

    try:
        result = fetch(args.code)
    except FetchError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    rec = build_record(args.code, result)
    out = Path(args.out)

    if args.merge and out.is_file():
        existing = json.loads(out.read_text(encoding="utf-8"))
        kept = {k: v for k, v in existing.items()
                if k not in ("device", "identity", "memory", "warnings")}
        rec = {**rec, **kept}
        if "memory" in existing and "memory" in rec:
            # 逐层合并：库给的容量覆盖同名键，手工写的分区表 / 起始地址原样保留。
            merged = dict(existing["memory"])
            for k, v in rec["memory"].items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = {**merged[k], **v}
                else:
                    merged[k] = v
            rec["memory"] = merged

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[OK] {rec['identity']['lcsc']} = {rec['identity']['title']}")
    if rec.get("memory"):
        for k, v in rec["memory"].items():
            if isinstance(v, dict) and v.get("size_bytes"):
                print(f"     {k}: {v['size_bytes']} B")
    for w in rec.get("warnings", []):
        print(f"     ! {w}")
    print(f"     -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
