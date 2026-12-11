"""enet_facts 的测试：主控选择规则与晶体识别。

不依赖客户端——用合成网表验证「选谁」「认不认成晶体」。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import enet_facts as ef


def comp(designator: str, pins: int, **props) -> dict:
    p = {"Designator": designator}
    p.update(props)
    return {
        "props": p,
        "altLibs": {"devices": [], "footprints": []},
        "pinInfoMap": {str(i): {"net": "N%d" % i} for i in range(pins)},
    }


def nl(components: dict) -> dict:
    return {"version": "2.0.0", "projectId": "x", "components": components}


def test_picks_most_pins():
    data = nl({"a": comp("R1", 2), "b": comp("U5", 100), "c": comp("C1", 2)})
    cid, c, reason = ef.pick_mcu(data)
    assert cid == "b"
    assert "引脚数最多" in reason


def test_tie_prefers_u_designator():
    data = nl({"a": comp("J1", 10), "b": comp("U2", 10)})
    cid, _, _ = ef.pick_mcu(data)
    assert cid == "b"


def test_explicit_designator_wins():
    data = nl({"a": comp("R1", 2), "b": comp("U5", 100)})
    cid, _, reason = ef.pick_mcu(data, "R1")
    assert cid == "a"
    assert "--designator" in reason


def test_missing_designator_raises():
    data = nl({"a": comp("U5", 4)})
    try:
        ef.pick_mcu(data, "U99")
    except ValueError as exc:
        assert "找不到位号" in str(exc)
    else:
        raise AssertionError("应当抛错")


def test_part_number_from_manufacturer_part(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text("{}", encoding="utf-8")
    data = nl({"m": comp("U5", 100, **{"Manufacturer Part": "STM32F407VET6TR",
                                       "Manufacturer": "ST(意法半导体)",
                                       "Supplier Part": "C5269943"})})
    f = ef.facts(p, data)
    assert f["mcu"]["part_number"] == "STM32F407VET6TR"
    assert f["mcu"]["lcsc"] == "C5269943"
    assert f["mcu"]["pin_count"] == 100


def test_crystal_requires_x_or_y_designator(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text("{}", encoding="utf-8")
    data = nl({
        "m": comp("U5", 100, **{"Manufacturer Part": "STM32F407VET6TR"}),
        "x": comp("X1", 2, **{"Name": "25MHz ±10ppm 12pF"}),
        "l": comp("L3", 2, **{"Name": "单路 0603磁珠 阻抗600Ω@100MHz"}),
    })
    f = ef.facts(p, data)
    assert [c["designator"] for c in f["crystals"]] == ["X1"]


def test_crystal_ignores_non_frequency_text(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text("{}", encoding="utf-8")
    data = nl({
        "m": comp("U5", 100, **{"Manufacturer Part": "STM32F407VET6TR"}),
        "x": comp("Y2", 2, **{"Name": "无源晶振"}),
    })
    f = ef.facts(p, data)
    assert f["crystals"] == []


def test_source_has_digest(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text('{"components": {}}', encoding="utf-8")
    f = ef.facts(p, nl({"m": comp("U5", 4, **{"Manufacturer Part": "X"})}))
    assert len(f["_source"]["sha256"]) == 64


def _named(pins: dict) -> dict:
    return {
        "props": {"Designator": "U5", "Manufacturer Part": "STM32F407VET6TR"},
        "pinInfoMap": {str(i): {"name": name, "net": net}
                       for i, (name, net) in enumerate(pins.items(), start=1)},
    }


def test_board_pins_maps_name_to_net(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text("{}", encoding="utf-8")
    f = ef.facts(p, nl({"m": _named({"PA2": "USART2_TX", "PA3": ""})}))
    assert f["board_pins"] == [
        {"name": "PA2", "net": "USART2_TX"},
        {"name": "PA3", "net": ""},
    ]


def test_provenance_only_when_requested(tmp_path):
    p = tmp_path / "n.enet"
    p.write_text("{}", encoding="utf-8")
    data = nl({"m": _named({"PA2": "USART2_TX"})})
    assert "_provenance" not in ef.facts(p, data)

    f = ef.facts(p, data, provenance="project")
    assert f["_provenance"]["kind"] == "project"
    assert f["_provenance"]["enet_sha256"] == f["_source"]["sha256"]

    try:
        ef.facts(p, data, provenance="guess")
    except ValueError as exc:
        assert "project / synthetic" in str(exc)
    else:
        raise AssertionError("未知来源类型应当抛错")
