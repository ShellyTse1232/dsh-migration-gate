"""gate.py 的判决逻辑测试。

说明：这里的输入是测试夹具，写在测试代码里，不是项目数据。
项目里任何"案例"数据都必须来自公开库或真实工程，不许手编（见 tools/fetch_device.py）。
"""

import copy
import json
from pathlib import Path

import gate
from test_fw_size import build_elf32, sample_sections

REPO = Path(__file__).resolve().parent.parent
DEVICE_PATH = REPO / "devices" / "stm32f407vgt6.json"
DEVICE = json.loads(DEVICE_PATH.read_text(encoding="utf-8"))


def clock_ok():
    """168MHz 标准配置（数学测试向量，不是任何真实项目的参数）。"""
    return {
        "sysclk_hz": 168000000,
        "hse_hz": 8000000,
        "pll": {"source": "HSE", "m": 8, "n": 336, "p": 2, "q": 7},
        "ahb_prescaler": 1,
        "apb1_prescaler": 4,
        "apb2_prescaler": 2,
        "can_bit_timing": {"baudrate_bps": 500000},
    }


def write(tmp_path, name, obj):
    p = tmp_path / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


def constraints(tmp_path, part="STM32F407VGT6", verified=False):
    return write(tmp_path, "constraints.json", {
        "target_mcu_model": {"part_number": part, "verified": verified},
        "clock_requirements": clock_ok(),
        "memory_budget": {"flash_bytes": {"capacity": 1048576}},
    })


def old_device(tmp_path, part):
    return write(tmp_path, "old.json", {"mcu": {"part_number": part}})


def verified_device_file(tmp_path):
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = True
    return write(tmp_path, "device.json", dev)


# ------------------------------------------------------------ 型号门禁

def test_model_mismatch_fails_and_skips_downstream(tmp_path):
    rep = gate.run(constraints(tmp_path), old_device(tmp_path, "STM32F103C8T6"),
                   None, DEVICE_PATH)
    assert rep["verdict"] == gate.FAIL
    assert rep["stages"][0]["verdict"] == gate.FAIL
    for s in rep["stages"][1:]:
        assert s.get("skipped") is True, s


def test_model_match_but_unverified_is_pending(tmp_path):
    rep = gate.run(constraints(tmp_path), old_device(tmp_path, "STM32F407VGT6"),
                   None, DEVICE_PATH)
    stages = {s["stage"]: s for s in rep["stages"]}
    assert stages["型号一致性"]["verdict"] == gate.PENDING
    assert stages["时钟与 CAN 位时序"].get("skipped") is None
    assert "SYSCLK" in stages["时钟与 CAN 位时序"]["summary"]


def test_missing_old_device_is_pending(tmp_path):
    rep = gate.run(constraints(tmp_path), tmp_path / "nope.json", None, DEVICE_PATH)
    assert rep["verdict"] == gate.PENDING
    assert "没有旧硬件描述文件" in rep["stages"][0]["summary"]


def test_missing_elf_keeps_size_stage_pending(tmp_path):
    rep = gate.run(constraints(tmp_path), old_device(tmp_path, "STM32F407VGT6"),
                   tmp_path / "nope.elf", DEVICE_PATH)
    size = [s for s in rep["stages"] if s["stage"] == "固件体积"][0]
    assert size["verdict"] == gate.PENDING
    assert "没有可测量的 ELF" in size["summary"]


# ------------------------------------------------------------ 全绿

def test_all_green_yields_pass(tmp_path):
    elf = build_elf32(tmp_path / "app.elf", sample_sections())
    rep = gate.run(constraints(tmp_path, verified=True),
                   old_device(tmp_path, "STM32F407VGT6"),
                   elf, verified_device_file(tmp_path))
    assert rep["verdict"] == gate.PASS, rep


# ------------------------------------------------------------ 判决优先级

def test_fail_beats_pending():
    assert max([gate.PENDING, gate.FAIL], key=lambda v: gate.RANK[v]) == gate.FAIL


def test_pending_beats_pass():
    assert max([gate.PASS, gate.PENDING], key=lambda v: gate.RANK[v]) == gate.PENDING


def test_report_is_json_serialisable(tmp_path):
    rep = gate.run(constraints(tmp_path), old_device(tmp_path, "STM32F103C8T6"),
                   None, DEVICE_PATH)
    json.dumps(rep, ensure_ascii=False)
