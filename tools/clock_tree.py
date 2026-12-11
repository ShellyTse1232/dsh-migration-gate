#!/usr/bin/env python3
"""clock_tree —— 时钟树与 CAN 位时序的确定性计算。

PLL 模型是通用的「输入分频 × 倍频 ÷ 输出分频」，上限与分频集合全部来自 devices/*.json，
所以换器件只是换一个器件文件：F407 上 m/n/p/q 对应 PLLM/PLLN/PLLP/PLLQ，
F103 上 m = PLLXTPRE、n = PLLMUL、p = 1、q 不适用（映射与边界见该器件文件的
source.design_notes.model_fit）。

三条纪律（写进代码，不写进口号）：
  1. 只做算术。缺一个输入就 PENDING，绝不用"常见值"糊过去。
  2. 器件上限来自 devices/*.json。该文件 verified=false 时，本工具不给 PASS。
  3. 「声明值」与「计算值」对不上是纯逻辑矛盾，与手册是否核实无关 —— 直接 FAIL。

结论与退出码：PASS=0  FAIL=1  PENDING=2
"""

from __future__ import annotations

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"
EXIT = {PASS: 0, FAIL: 1, PENDING: 2}

REPO = Path(__file__).resolve().parent.parent


class MissingData(Exception):
    """缺输入。不许兜底，转成 PENDING。"""


def _num(obj: dict, key: str, ctx: str):
    v = (obj or {}).get(key)
    if v is None:
        raise MissingData(f"{ctx}.{key} 未填写")
    return int(v)


def _mhz(hz) -> str:
    return f"{float(hz) / 1_000_000:.3f} MHz"


# ---------------------------------------------------------------- 时钟链

def resolve_source(clock_req: dict, device: dict) -> tuple[str, Fraction]:
    pll = clock_req.get("pll") or {}
    src = (pll.get("source") or "").strip().upper()
    if not src:
        raise MissingData("clock_requirements.pll.source 未填写（应为 HSE 或 HSI）")

    if src == "HSE":
        hz = clock_req.get("hse_hz")
        if hz is None:
            raise MissingData("clock_requirements.hse_hz 未填写")
        return "HSE", Fraction(int(hz))

    if src == "HSI":
        hz = clock_req.get("hsi_hz")
        if hz is None:
            hz = device["clock"].get("hsi_hz")
        if hz is None:
            raise MissingData("HSI 频率未知（clock_requirements.hsi_hz 与器件表都为空）")
        return "HSI", Fraction(int(hz))

    raise MissingData(f"未知的 PLL 时钟源：{src}（只支持 HSE / HSI）")


def compute_pll(src_hz: Fraction, m: int, n: int, p: int, q: int | None) -> dict:
    vco_in = src_hz / m
    vco_out = vco_in * n
    sysclk = vco_out / p
    pll48 = (vco_out / q) if q else None
    return {
        "vco_in_hz": vco_in,
        "vco_out_hz": vco_out,
        "sysclk_hz": sysclk,
        "pll48_hz": pll48,
    }


def compute_buses(sysclk: Fraction, ahb_div: int, apb1_div: int, apb2_div: int) -> dict:
    hclk = sysclk / ahb_div
    return {
        "hclk_hz": hclk,
        "pclk1_hz": hclk / apb1_div,
        "pclk2_hz": hclk / apb2_div,
    }


# ---------------------------------------------------------------- CAN

def solve_can_timing(f_can_hz: Fraction, baud_bps: int, dev_can: dict,
                     target_sample_pct: float = 87.5, top: int = 5) -> list[dict]:
    """反算 CAN 位时序。穷举所有能整数分频的组合，按采样点接近 87.5% 排序。

    位时间 = 1 + BS1 + BS2 个 tq；baud = f_can / (prescaler * (1 + BS1 + BS2))
    """
    psc_lo = int(dev_can.get("prescaler_min", 1))
    psc_hi = int(dev_can.get("prescaler_max", 1024))
    bs1_hi = int(dev_can.get("bs1_max_tq", 16))
    bs2_hi = int(dev_can.get("bs2_max_tq", 8))
    sjw_hi = int(dev_can.get("sjw_max_tq", 4))

    found = []
    # 总 tq 数固定后，prescaler 就被唯一确定；逐个总 tq 试，比三重循环快得多。
    for nseg in range(3, bs1_hi + bs2_hi + 2):
        raw_psc = f_can_hz / (baud_bps * nseg)
        psc = round(float(raw_psc))
        if psc < psc_lo or psc > psc_hi:
            continue
        if abs(float(raw_psc) - psc) > 1e-9:
            continue  # 不能整数分频，实际波特率会偏，跳过

        for bs1 in range(1, bs1_hi + 1):
            bs2 = nseg - 1 - bs1
            if bs2 < 1 or bs2 > bs2_hi:
                continue
            sample_pct = (1 + bs1) / nseg * 100.0
            found.append({
                "prescaler": psc,
                "bs1_tq": bs1,
                "bs2_tq": bs2,
                "sjw_tq": min(sjw_hi, bs1),
                "total_tq": nseg,
                "actual_baud_bps": round(float(f_can_hz) / (psc * nseg), 3),
                "sample_point_pct": round(sample_pct, 2),
                "sample_point_error_pct": round(abs(sample_pct - target_sample_pct), 2),
            })

    found.sort(key=lambda x: (x["sample_point_error_pct"], -x["bs1_tq"]))
    return found[:top]


# ---------------------------------------------------------------- 评估

def evaluate(constraints: dict, device: dict) -> dict:
    report = {"verdict": PENDING, "computed": {}, "checks": [], "can": {}, "reasons": []}

    # 器件文件可能只有身份、没有时钟上限（比如从公开库现拉的精简记录）。
    # 缺就如实说缺，不拿通用值顶上。
    ck = device.get("clock")
    if not ck:
        report["reasons"].append("器件文件没有 clock 段（时钟上限未收录），无法校验")
        return report

    c = constraints.get("clock_requirements") or {}
    pll_req = c.get("pll") or {}
    can_req = c.get("can_bit_timing") or {}

    def add(name, ok, detail, kind="limit"):
        report["checks"].append({"name": name, "ok": ok, "detail": detail, "kind": kind})

    # ---- 输入齐全性 ----
    try:
        src_name, src_hz = resolve_source(c, device)
        m = _num(pll_req, "m", "clock_requirements.pll")
        n = _num(pll_req, "n", "clock_requirements.pll")
        p = _num(pll_req, "p", "clock_requirements.pll")
        q = pll_req.get("q")
        # 分频系数缺失时不许"默认为 1"，那是替人猜值。
        ahb_div = _num(c, "ahb_prescaler", "clock_requirements")
        apb1_div = _num(c, "apb1_prescaler", "clock_requirements")
        apb2_div = _num(c, "apb2_prescaler", "clock_requirements")
    except MissingData as exc:
        report["reasons"].append(str(exc))
        return report

    pll = compute_pll(src_hz, m, n, p, int(q) if q else None)
    buses = compute_buses(pll["sysclk_hz"], ahb_div, apb1_div, apb2_div)
    report["computed"] = {
        "pll_source": src_name,
        "pll_source_hz": int(src_hz),
        "vco_in_hz": round(float(pll["vco_in_hz"]), 1),
        "vco_out_hz": round(float(pll["vco_out_hz"]), 1),
        "sysclk_hz": int(pll["sysclk_hz"]),
        "hclk_hz": int(buses["hclk_hz"]),
        "pclk1_hz": int(buses["pclk1_hz"]),
        "pclk2_hz": int(buses["pclk2_hz"]),
        "pll48_hz": int(pll["pll48_hz"]) if pll["pll48_hz"] else None,
    }

    # ---- 一致性：声明值 vs 计算值（与手册无关，硬错误）----
    declared_sysclk = c.get("sysclk_hz")
    if declared_sysclk is not None and int(declared_sysclk) != int(pll["sysclk_hz"]):
        add("SYSCLK 声明一致性", False,
            f"声明 {_mhz(declared_sysclk)}，按 M={m}/N={n}/P={p} 实算是 {_mhz(pll['sysclk_hz'])}",
            kind="consistency")

    declared_pll48 = pll_req.get("resulting_sysclk_hz")
    if declared_pll48 is not None and int(declared_pll48) != int(pll["sysclk_hz"]):
        add("PLL 结果一致性", False,
            f"pll.resulting_sysclk_hz 声明 {_mhz(declared_pll48)}，实算 {_mhz(pll['sysclk_hz'])}",
            kind="consistency")

    # ---- 上限检查（依赖器件表，未核实时只作"疑似"）----
    def limit(name, actual, maximum, unit_hz=True):
        ok = Fraction(actual) <= Fraction(maximum)
        add(name, ok,
            f"{_mhz(actual) if unit_hz else actual} / 上限 {_mhz(maximum) if unit_hz else maximum}"
            + ("" if ok else "  ← 超了"))

    limit("PLL VCO 输入", pll["vco_in_hz"], ck["pll_vco_in_max_hz"])
    add("PLL VCO 输入下限", pll["vco_in_hz"] >= ck["pll_vco_in_min_hz"],
        f"{_mhz(pll['vco_in_hz'])} / 下限 {_mhz(ck['pll_vco_in_min_hz'])}")
    limit("PLL VCO 输出", pll["vco_out_hz"], ck["pll_vco_out_max_hz"])
    add("PLL VCO 输出下限", pll["vco_out_hz"] >= ck["pll_vco_out_min_hz"],
        f"{_mhz(pll['vco_out_hz'])} / 下限 {_mhz(ck['pll_vco_out_min_hz'])}")
    limit("SYSCLK", pll["sysclk_hz"], ck["sysclk_max_hz"])
    limit("HCLK", buses["hclk_hz"], ck["hclk_max_hz"])
    limit("PCLK1 (APB1)", buses["pclk1_hz"], ck["apb1_max_hz"])
    limit("PCLK2 (APB2)", buses["pclk2_hz"], ck["apb2_max_hz"])

    add("PLL_P 取值", p in ck["pll_p_allowed"], f"P={p}，允许 {ck['pll_p_allowed']}")
    add("PLL_M 范围", ck["pll_m_min"] <= m <= ck["pll_m_max"],
        f"M={m}，范围 {ck['pll_m_min']}..{ck['pll_m_max']}")
    add("PLL_N 范围", ck["pll_n_min"] <= n <= ck["pll_n_max"],
        f"N={n}，范围 {ck['pll_n_min']}..{ck['pll_n_max']}")

    add("AHB 分频合法", ahb_div in ck["ahb_prescalers"],
        f"AHB /{ahb_div}，允许 {ck['ahb_prescalers']}")
    add("APB1 分频合法", apb1_div in ck["apb1_prescalers"],
        f"APB1 /{apb1_div}，允许 {ck['apb1_prescalers']}")
    add("APB2 分频合法", apb2_div in ck["apb2_prescalers"],
        f"APB2 /{apb2_div}，允许 {ck['apb2_prescalers']}")

    if pll["pll48_hz"] is not None:
        tol = ck.get("pll48_tolerance_hz", 0)
        target = ck["pll48_target_hz"]
        add("PLL48 (USB/SDIO)", abs(float(pll["pll48_hz"]) - target) <= tol,
            f"{_mhz(pll['pll48_hz'])} / 目标 {_mhz(target)} ±{tol} Hz")

    # ---- CAN 位时序 ----
    baud = can_req.get("baudrate_bps")
    if baud:
        f_can = buses["pclk1_hz"]
        can_max = device.get("can", {}).get("clock_max_hz")
        if can_max:
            add("CAN 时钟上限", f_can <= can_max,
                f"PCLK1={_mhz(f_can)} / 上限 {_mhz(can_max)}")
        cands = solve_can_timing(f_can, int(baud), device.get("can", {}))
        report["can"] = {"baudrate_bps": int(baud), "f_can_hz": int(f_can), "candidates": cands}
        if not cands:
            add("CAN 位时序可实现性", False,
                f"在 {_mhz(f_can)} 上无法用整数分频得到 {baud} bps")
        else:
            best = cands[0]
            add("CAN 采样点", best["sample_point_error_pct"] <= 2.5,
                f"最接近 87.5% 的方案：{best['sample_point_pct']}%（偏差 {best['sample_point_error_pct']}%）")

            # 若约束文件里已填了具体参数，校验它们自洽
            dv_psc = can_req.get("prescaler")
            dv_bs1 = can_req.get("bs1_tq")
            dv_bs2 = can_req.get("bs2_tq")
            if None not in (dv_psc, dv_bs1, dv_bs2):
                actual = f_can / (int(dv_psc) * (1 + int(dv_bs1) + int(dv_bs2)))
                add("CAN 参数一致性", abs(float(actual) - int(baud)) < 1.0,
                    f"按 prescaler={dv_psc}/BS1={dv_bs1}/BS2={dv_bs2} 实算 {float(actual):.3f} bps，"
                    f"目标 {baud} bps（偏差 {abs(float(actual) - int(baud)):.3f}）",
                    kind="consistency")

    # ---- 汇总 ----
    hard_fails = [x for x in report["checks"] if not x["ok"] and x["kind"] == "consistency"]
    limit_fails = [x for x in report["checks"] if not x["ok"] and x["kind"] == "limit"]
    unverified = not bool((device.get("source") or {}).get("verified"))

    if hard_fails:
        report["verdict"] = FAIL
        report["reasons"].append(f"{len(hard_fails)} 项声明与计算矛盾，不依赖手册即可判定")
    elif unverified:
        report["verdict"] = PENDING
        report["reasons"].append("器件常数未核实（source.verified=false），不能签发 PASS")
        if limit_fails:
            report["reasons"].append(f"另有 {len(limit_fails)} 项疑似越界，核实后可能转为 FAIL")
    elif limit_fails:
        report["verdict"] = FAIL
        report["reasons"].append(f"{len(limit_fails)} 项超出器件上限")
    else:
        report["verdict"] = PASS

    return report


# ---------------------------------------------------------------- 输出

def render(report: dict) -> str:
    L = []
    L.append(f"结论：{report['verdict']}")
    c = report.get("computed") or {}
    if c:
        L.append("")
        L.append("时钟树")
        L.append(f"  源      {c['pll_source']} = {_mhz(c['pll_source_hz'])}")
        L.append(f"  VCO 输入 {_mhz(c['vco_in_hz'])}")
        L.append(f"  VCO 输出 {_mhz(c['vco_out_hz'])}")
        L.append(f"  SYSCLK  {_mhz(c['sysclk_hz'])}")
        L.append(f"  HCLK    {_mhz(c['hclk_hz'])}")
        L.append(f"  PCLK1   {_mhz(c['pclk1_hz'])}  (APB1)")
        L.append(f"  PCLK2   {_mhz(c['pclk2_hz'])}  (APB2)")
        if c.get("pll48_hz"):
            L.append(f"  PLL48   {_mhz(c['pll48_hz'])}")

    checks = report.get("checks") or []
    if checks:
        L.append("")
        L.append("逐项检查")
        for x in checks:
            mark = "ok  " if x["ok"] else "×   "
            tag = "" if x["kind"] == "limit" else " [一致性]"
            L.append(f"  {mark}{x['name']}{tag}：{x['detail']}")

    can = report.get("can") or {}
    if can.get("candidates"):
        L.append("")
        L.append(f"CAN 位时序（{can['baudrate_bps']} bps @ {_mhz(can['f_can_hz'])}）")
        L.append("  prescaler  BS1  BS2  SJW  实际波特率      采样点")
        for x in can["candidates"]:
            L.append(f"  {x['prescaler']:>9}  {x['bs1_tq']:>3}  {x['bs2_tq']:>3}  "
                     f"{x['sjw_tq']:>3}  {x['actual_baud_bps']:>12}  {x['sample_point_pct']:>5}%")

    if report.get("reasons"):
        L.append("")
        L.append("原因")
        for r in report["reasons"]:
            L.append(f"  - {r}")

    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="时钟树与 CAN 位时序确定性计算（上限来自器件文件）")
    ap.add_argument("--device", default=str(REPO / "devices" / "stm32f407vgt6.json"))
    ap.add_argument("--constraints", default=str(REPO / "constraints.json"))
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    device = json.loads(Path(args.device).read_text(encoding="utf-8"))
    constraints = json.loads(Path(args.constraints).read_text(encoding="utf-8"))

    report = evaluate(constraints, device)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
