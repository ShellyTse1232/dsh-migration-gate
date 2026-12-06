import copy
import json
from fractions import Fraction
from pathlib import Path

import clock_tree as ct

REPO = Path(__file__).resolve().parent.parent
DEVICE = json.loads((REPO / "devices" / "stm32f407vgt6.json").read_text(encoding="utf-8"))


def valid_clock_req():
    """8MHz HSE / M=8 / N=336 / P=2 / Q=7 → 168MHz，APB1=42MHz，APB2=84MHz。"""
    return {
        "sysclk_hz": 168000000,
        "hse_hz": 8000000,
        "pll": {"source": "HSE", "m": 8, "n": 336, "p": 2, "q": 7},
        "ahb_prescaler": 1,
        "apb1_prescaler": 4,
        "apb2_prescaler": 2,
        "can_bit_timing": {"baudrate_bps": 500000},
    }


def constraints_with(clock_req):
    return {"clock_requirements": clock_req}


def verified_device():
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = True
    return dev


def unverified_device():
    """把证据开关关掉，用来验证"没证据就不签 PASS"这条纪律仍然生效。"""
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = False
    return dev


# ------------------------------------------------------------ 正向

def test_valid_config_computes_expected_frequencies_even_without_evidence():
    rep = ct.evaluate(constraints_with(valid_clock_req()), unverified_device())
    c = rep["computed"]
    assert c["sysclk_hz"] == 168_000_000
    assert c["hclk_hz"] == 168_000_000
    assert c["pclk1_hz"] == 42_000_000
    assert c["pclk2_hz"] == 84_000_000
    assert c["pll48_hz"] == 48_000_000
    # 数值照算，但器件常数未核实 → 不给 PASS
    assert rep["verdict"] == ct.PENDING
    assert any("未核实" in r for r in rep["reasons"])


def test_valid_config_passes_with_verified_device():
    # 仓库里的 F407 器件文件已经逐条核对过（source.verification 16 条），所以同一份输入应当 PASS。
    rep = ct.evaluate(constraints_with(valid_clock_req()), DEVICE)
    assert rep["verdict"] == ct.PASS, rep["reasons"]


def test_verified_device_with_good_config_passes():
    rep = ct.evaluate(constraints_with(valid_clock_req()), verified_device())
    assert rep["verdict"] == ct.PASS, rep["reasons"]


# ------------------------------------------------------------ 越界

def test_over_sysclk_fails_when_device_verified():
    dev = verified_device()
    req = valid_clock_req()
    req["pll"]["n"] = 432          # 8/8*432/2 = 216MHz > 168MHz
    rep = ct.evaluate(constraints_with(req), dev)
    assert rep["verdict"] == ct.FAIL
    assert any(not x["ok"] for x in rep["checks"])


def test_vco_input_out_of_range_flagged():
    req = valid_clock_req()
    req["pll"]["m"] = 2            # VCO 输入 = 4MHz > 2MHz 上限
    rep = ct.evaluate(constraints_with(req), DEVICE)
    names = {x["name"]: x for x in rep["checks"]}
    assert names["PLL VCO 输入"]["ok"] is False


# ------------------------------------------------------------ 一致性（与手册无关）

def test_declared_sysclk_mismatch_is_hard_fail_even_unverified():
    req = valid_clock_req()
    req["sysclk_hz"] = 100_000_000      # 声明 100MHz，实算 168MHz
    rep = ct.evaluate(constraints_with(req), DEVICE)
    assert rep["verdict"] == ct.FAIL
    bad = [x for x in rep["checks"] if x["kind"] == "consistency" and not x["ok"]]
    assert bad, "应报出声明值与计算值的矛盾"


def test_can_declared_params_inconsistent_is_hard_fail():
    req = valid_clock_req()
    req["can_bit_timing"].update({"prescaler": 6, "bs1_tq": 15, "bs2_tq": 8})
    # 42MHz/(6*24) = 291666 bps，不是 500k
    rep = ct.evaluate(constraints_with(req), DEVICE)
    bad = [x for x in rep["checks"] if x["name"] == "CAN 参数一致性" and not x["ok"]]
    assert bad


# ------------------------------------------------------------ 缺数据

def test_missing_input_is_pending_not_guess():
    req = {"hse_hz": 8000000, "pll": {"source": "HSE"}}   # M/N/P 全空
    rep = ct.evaluate(constraints_with(req), DEVICE)
    assert rep["verdict"] == ct.PENDING
    assert rep["reasons"]


def test_missing_pll_source_is_pending():
    rep = ct.evaluate(constraints_with({"hse_hz": 8000000, "pll": {}}), DEVICE)
    assert rep["verdict"] == ct.PENDING


# ------------------------------------------------------------ CAN 位时序

def test_can_500k_on_42mhz_has_exact_solution():
    cands = ct.solve_can_timing(Fraction(42_000_000), 500_000, DEVICE["can"])
    assert cands, "42MHz 上 500k 应当可整数分频"
    best = cands[0]
    assert best["actual_baud_bps"] == 500_000.0
    assert best["prescaler"] * best["total_tq"] == 84
    assert abs(best["sample_point_pct"] - 87.5) <= 2.5


def test_can_impossible_baud_returns_no_candidates():
    cands = ct.solve_can_timing(Fraction(42_000_000), 333_333, DEVICE["can"])
    assert cands == []


def test_can_candidates_are_all_exact():
    for c in ct.solve_can_timing(Fraction(42_000_000), 250_000, DEVICE["can"]):
        assert c["actual_baud_bps"] == 250_000.0
