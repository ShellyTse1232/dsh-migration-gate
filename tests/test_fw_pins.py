"""fw_pins.py 的解析测试：只测提取，不测判决。"""

from pathlib import Path

import fw_pins


def test_parse_ioc_lines(tmp_path):
    p = tmp_path / "x.ioc"
    p.write_text(
        "Mcu.CPN=STM32F407VET6\n"
        "PA0-WKUP.Signal=UART4_TX\n"
        "PB8.Signal=CAN1_RX\n"
        "PB9.Signal=CAN1_TX\n"
        "PB9.GPIO_Label=unused\n",
        encoding="utf-8")
    info = fw_pins.extract(p)
    assert info["mcu"] == "STM32F407VET6"
    assert info["pins"] == {"PA0": "UART4_TX", "PB8": "CAN1_RX", "PB9": "CAN1_TX"}
    assert info["signals"]["CAN1_RX"] == "PB8"


def test_parse_c_table(tmp_path):
    p = tmp_path / "main.c"
    p.write_text(
        '#define TARGET_MCU "STM32F407VGT6"\n'
        "static const pin_cfg_t t[] = {\n"
        '    {"CAN1_TX", "PB9", 9},\n'
        '    {"USB_DM", "PA11", 10},\n'
        "};\n",
        encoding="utf-8")
    info = fw_pins.extract(p)
    assert info["mcu"] == "STM32F407VGT6"
    assert info["pins"] == {"PB9": "CAN1_TX", "PA11": "USB_DM"}


def test_normalize_mcu_strips_reel_suffix():
    assert fw_pins.normalize_mcu("STM32F407VET6TR") == "STM32F407VET6"
    assert fw_pins.normalize_mcu("STM32F407VET6") == "STM32F407VET6"
    assert fw_pins.normalize_mcu("STM32F407VGT6") != "STM32F407VET6"


def test_parse_ioc_clock_and_can(tmp_path):
    p = tmp_path / "1.ioc"
    p.write_text(
        "Mcu.CPN=STM32F407VET6\n"
        "RCC.HSE_VALUE=25000000\n"
        "RCC.PLLM=25\n"
        "RCC.PLLN=336\n"
        "RCC.PLLQ=7\n"
        "RCC.SYSCLKFreq_VALUE=168000000\n"
        "RCC.AHBFreq_Value=168000000\n"
        "RCC.APB1Freq_Value=42000000\n"
        "RCC.APB2Freq_Value=84000000\n"
        "RCC.VCOInputFreq_Value=1000000\n"
        "RCC.VCOOutputFreq_Value=336000000\n"
        "RCC.PLLCLKFreq_Value=168000000\n"
        "RCC.PLLQCLKFreq_Value=48000000\n"
        "CAN1.Prescaler=\\ 6\n"
        "CAN1.BS1=CAN_BS1_3TQ\n"
        "CAN1.BS2=CAN_BS2_3TQ\n"
        "CAN1.CalculateBaudRate=1000000\n",
        encoding="utf-8")
    info = fw_pins.extract(p)
    assert info["clock"]["pll"] == {"m": 25, "n": 336, "p": 2, "q": 7}
    assert info["clock"]["hse_hz"] == 25000000
    assert info["clock"]["apb1_prescaler"] == 4
    assert info["clock"]["apb2_prescaler"] == 2
    assert info["can"]["CAN1"]["prescaler"] == 6
    assert info["can"]["CAN1"]["bs1_tq"] == 3
    assert info["can"]["CAN1"]["baudrate_bps"] == 1000000


def test_parse_c_clock(tmp_path):
    p = tmp_path / "main.c"
    p.write_text(
        '#define TARGET_MCU "STM32F407VGT6"\n'
        "static const pin_cfg_t t[] = { {\"CAN1_TX\", \"PB9\", 9} };\n"
        "RCC_PLLCFGR = (8UL << 0) | (336UL << 6) | (0UL << 16) | (1UL << 22) | (7UL << 24);\n"
        "cfgr |= (0UL << 4);\n"
        "cfgr |= (5UL << 10);\n"
        "cfgr |= (4UL << 13);\n",
        encoding="utf-8")
    info = fw_pins.extract(p)
    assert info["clock"]["pll"] == {"m": 8, "n": 336, "p": 2, "q": 7}
    assert info["clock"]["ahb_prescaler"] == 1
    assert info["clock"]["apb1_prescaler"] == 4
    assert info["clock"]["apb2_prescaler"] == 2
    assert info["can"] == {}
