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


def constraints(tmp_path, part="STM32F407VGT6", verified=False, extra=None):
    data = {
        "target_mcu_model": {"part_number": part, "verified": verified},
        "clock_requirements": clock_ok(),
        "memory_budget": {"flash_bytes": {"capacity": 1048576}},
        "old_source": {"kind": "synthetic"},
    }
    if extra:
        data.update(extra)
    return write(tmp_path, "constraints.json", data)


def old_device(tmp_path, part, kind="synthetic", provenance=None):
    data = {"mcu": {"part_number": part}, "_provenance": provenance or {"kind": kind}}
    return write(tmp_path, "old.json", data)


def verified_device_file(tmp_path):
    dev = copy.deepcopy(DEVICE)
    dev["source"]["verified"] = True
    return write(tmp_path, "device.json", dev)


def firmware_c(tmp_path, name="fw.c", signal="CAN1_TX", pin="PB9", mcu="STM32F407VGT6"):
    text = (
        '#define TARGET_MCU "' + mcu + '"\n'
        'static const pin_cfg_t g_pin_cfg[] = {\n'
        '    {"' + signal + '", "' + pin + '", 9},\n'
        '};\n'
    )
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def stages_of(rep):
    return {s["stage"]: s for s in rep["stages"]}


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
    stages = stages_of(rep)
    assert stages["型号一致性"]["verdict"] == gate.PENDING
    assert stages["时钟与 CAN 位时序"].get("skipped") is None
    assert "SYSCLK" in stages["时钟与 CAN 位时序"]["summary"]

def test_missing_old_device_is_pending(tmp_path):
    rep = gate.run(constraints(tmp_path), tmp_path / "nope.json", None, DEVICE_PATH)
    assert rep["verdict"] == gate.PENDING
    assert "没有旧硬件描述文件" in stages_of(rep)["型号一致性"]["summary"]

def test_missing_elf_keeps_size_stage_pending(tmp_path):
    rep = gate.run(constraints(tmp_path), old_device(tmp_path, "STM32F407VGT6"),
                   tmp_path / "nope.elf", DEVICE_PATH)
    size = stages_of(rep)["固件体积"]
    assert size["verdict"] == gate.PENDING
    assert "没有可测量的 ELF" in size["summary"]


# ------------------------------------------------------------ 旧板事实来源

def test_missing_old_source_is_pending(tmp_path):
    data = {"target_mcu_model": {"part_number": "STM32F407VGT6", "verified": True},
            "clock_requirements": clock_ok(),
            "memory_budget": {"flash_bytes": {"capacity": 1048576}}}
    rep = gate.run(write(tmp_path, "c.json", data), old_device(tmp_path, "STM32F407VGT6"),
                   None, DEVICE_PATH)
    assert stages_of(rep)["旧板事实来源"]["verdict"] == gate.PENDING

def test_source_kind_mismatch_fails(tmp_path):
    rep = gate.run(constraints(tmp_path),
                   old_device(tmp_path, "STM32F407VGT6", kind="project",
                              provenance={"kind": "project", "enet_sha256": "abc"}),
                   None, DEVICE_PATH)
    assert stages_of(rep)["旧板事实来源"]["verdict"] == gate.FAIL

def test_source_hash_mismatch_fails(tmp_path):
    rep = gate.run(constraints(tmp_path, extra={"old_source": {"kind": "project", "enet_sha256": "aaa"}}),
                   old_device(tmp_path, "STM32F407VGT6", kind="project",
                              provenance={"kind": "project", "enet_sha256": "bbb"}),
                   None, DEVICE_PATH)
    assert stages_of(rep)["旧板事实来源"]["verdict"] == gate.FAIL

def test_source_hash_match_passes(tmp_path):
    rep = gate.run(constraints(tmp_path, extra={"old_source": {"kind": "project", "enet_sha256": "abc"}}),
                   old_device(tmp_path, "STM32F407VGT6", kind="project",
                              provenance={"kind": "project", "enet_sha256": "abc"}),
                   None, DEVICE_PATH)
    assert stages_of(rep)["旧板事实来源"]["verdict"] == gate.PASS


# ------------------------------------------------------------ 引脚占用与复用

def pin_constraints(tmp_path, mapping, board, **kw):
    return constraints(tmp_path, extra={"pins_mapping": mapping, "board_pins": board}, **kw)

def test_pin_occupied_fails(tmp_path):
    rep = gate.run(
        pin_constraints(tmp_path,
                        [{"signal": "CAN1_RX", "target_pin": "PB8", "board_net": "CAN1_RX"}],
                        [{"name": "PB8", "net": "I2C1_SCL"}]),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    stage = stages_of(rep)["引脚占用与复用"]
    assert stage["verdict"] == gate.FAIL
    assert any("I2C1_SCL" in r for r in stage["reasons"])

def test_pin_unconnected_is_pending(tmp_path):
    rep = gate.run(
        pin_constraints(tmp_path,
                        [{"signal": "CAN1_TX", "target_pin": "PB9", "board_net": "CAN1_TX"}],
                        [{"name": "PB9", "net": ""}]),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    assert stages_of(rep)["引脚占用与复用"]["verdict"] == gate.PENDING

def test_pin_duplicate_assignment_fails(tmp_path):
    rep = gate.run(
        pin_constraints(tmp_path,
                        [{"signal": "CAN1_TX", "target_pin": "PB9", "board_net": "PB9"},
                         {"signal": "CAN1_RX", "target_pin": "PB9", "board_net": "PB9"}],
                        [{"name": "PB9", "net": "PB9"}]),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    assert stages_of(rep)["引脚占用与复用"]["verdict"] == gate.FAIL

def test_pin_capability_fails(tmp_path):
    rep = gate.run(
        pin_constraints(tmp_path,
                        [{"signal": "CAN1_TX", "target_pin": "PA11", "board_net": "USB_D-"}],
                        [{"name": "PA11", "net": "USB_D-"}]),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    stage = stages_of(rep)["引脚占用与复用"]
    assert stage["verdict"] == gate.FAIL
    assert any("不支持" in r for r in stage["reasons"])

def test_missing_board_pin_is_pending(tmp_path):
    rep = gate.run(
        pin_constraints(tmp_path,
                        [{"signal": "CAN1_TX", "target_pin": "PB9", "board_net": "PB9"}],
                        []),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    assert stages_of(rep)["引脚占用与复用"]["verdict"] == gate.PENDING


# ------------------------------------------------------------ 固件适配性

def fw_constraints(tmp_path, signal="CAN1_TX", pin="PB9"):
    return constraints(
        tmp_path, verified=True,
        extra={"pins_mapping": [{"signal": signal, "target_pin": pin, "board_net": pin}],
               "board_pins": [{"name": pin, "net": pin}],
               "firmware": {"pins": "fw.c"}},
    )

def test_firmware_mismatch_fails(tmp_path):
    firmware_c(tmp_path, signal="CAN1_TX", pin="PB8")
    rep = gate.run(fw_constraints(tmp_path), old_device(tmp_path, "STM32F407VGT6"),
                   None, DEVICE_PATH)
    stage = stages_of(rep)["固件适配性"]
    assert stage["verdict"] == gate.FAIL
    assert any("PB8" in r for r in stage["reasons"])

def test_firmware_missing_is_pending(tmp_path):
    rep = gate.run(
        constraints(tmp_path, extra={"pins_mapping": [{"signal": "CAN1_TX", "target_pin": "PB9"}],
                                     "board_pins": [{"name": "PB9", "net": "PB9"}],
                                     "firmware": {"pins": "nope.c"}}),
        old_device(tmp_path, "STM32F407VGT6"), None, DEVICE_PATH)
    assert stages_of(rep)["固件适配性"]["verdict"] == gate.PENDING

def test_firmware_mcu_mismatch_fails(tmp_path):
    firmware_c(tmp_path, mcu="STM32F103C8T6")
    rep = gate.run(fw_constraints(tmp_path), old_device(tmp_path, "STM32F407VGT6"),
                   None, DEVICE_PATH)
    assert stages_of(rep)["固件适配性"]["verdict"] == gate.FAIL


# ------------------------------------------------------------ 全绿

def test_all_green_yields_pass(tmp_path):
    elf = build_elf32(tmp_path / "app.elf", sample_sections())
    firmware_c(tmp_path)
    rep = gate.run(
        constraints(tmp_path, verified=True,
                    extra={"pins_mapping": [{"signal": "CAN1_TX", "target_pin": "PB9", "board_net": "PB9"}],
                           "board_pins": [{"name": "PB9", "net": "PB9"}],
                           "firmware": {"pins": "fw.c"}}),
        old_device(tmp_path, "STM32F407VGT6"), elf, verified_device_file(tmp_path))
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
