"""pin_check 的测试。

用一份手写的小 XML 夹具验证解析与判定；再用仓库里那份 ST 官方数据做一次真实核对
（后者证明"官方数据里 PB8 确实能当 CAN1_RX"不是我们编的）。
"""

from pathlib import Path

import pin_check

REPO = Path(__file__).resolve().parent.parent
OFFICIAL = REPO / "devices" / "evidence" / "STM32F407VGTx.pin-data.xml"

FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<Mcu xmlns="http://dummy.com">
  <Pin Name="VSS" Position="10" Type="Power"/>
  <Pin Name="PB8" Position="95" Type="I/O">
    <Signal Name="CAN1_RX"/>
    <Signal Name="I2C1_SCL"/>
  </Pin>
  <Pin Name="PA11" Position="70" Type="I/O">
    <Signal Name="CAN1_RX"/>
    <Signal Name="USB_OTG_FS_DM"/>
  </Pin>
</Mcu>
"""


def write_fixture(tmp_path):
    path = tmp_path / "mcu.xml"
    path.write_text(FIXTURE, encoding="utf-8")
    return path


def test_self_closing_pin_does_not_swallow_following_pins(tmp_path):
    pins = pin_check.load_pin_data(write_fixture(tmp_path))
    # VSS 是自闭合标签，必须仍然是一个独立引脚；PB8 不能被它吞掉。
    assert "VSS" in pins and pins["VSS"] == set()
    assert pins["PB8"] == {"CAN1_RX", "I2C1_SCL"}
    assert pins["PA11"] == {"CAN1_RX", "USB_OTG_FS_DM"}


def test_check_accepts_supported_signal(tmp_path):
    pins = pin_check.load_pin_data(write_fixture(tmp_path))
    r = pin_check.check(pins, "CAN1_RX", "PB8")
    assert r["ok"] is True and r["matched"] == "CAN1_RX"


def test_check_rejects_wrong_signal_and_suggests_relatives(tmp_path):
    pins = pin_check.load_pin_data(write_fixture(tmp_path))
    r = pin_check.check(pins, "CAN1_TX", "PA11")
    assert r["ok"] is False
    assert "CAN1_RX" in r["reason"]


def test_unknown_pin_is_rejected(tmp_path):
    pins = pin_check.load_pin_data(write_fixture(tmp_path))
    r = pin_check.check(pins, "CAN1_TX", "PZ99")
    assert r["ok"] is False
    assert "没有这个引脚" in r["reason"]


def test_signal_alias_maps_usb_names(tmp_path):
    pins = pin_check.load_pin_data(write_fixture(tmp_path))
    assert pin_check.check(pins, "USB_DM", "PA11")["ok"] is True
    assert pin_check.normalize("USB_D-") == "USB_OTG_FS_DM"


def test_official_data_confirms_blue_pill_can_pins():
    # 这条不是夹具：数据是仓库里固化的 ST 官方文件。
    pins = pin_check.load_pin_data(OFFICIAL)
    assert pin_check.check(pins, "CAN1_TX", "PB9")["ok"] is True
    assert pin_check.check(pins, "CAN1_RX", "PB8")["ok"] is True
    assert pin_check.check(pins, "USB_DM", "PA11")["ok"] is True
    assert pin_check.check(pins, "CAN1_TX", "PA11")["ok"] is False
