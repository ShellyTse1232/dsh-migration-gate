"""netlist_check 的测试：比对口径与判定。

这里不连客户端——只验证「给定两份网表，结论对不对」。
真实导出用 `python tools/netlist_check.py export --session <sid> --out x.enet`。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import netlist_check as nc


def make_netlist(components: dict, project_id: str = "p1") -> dict:
    return {"version": "2.0.0", "projectId": project_id, "components": components}


def comp(designator: str, pin_net: dict[str, str], **props) -> dict:
    base = {"Designator": designator, "Device": "dev1", "Symbol": "sym1",
            "Footprint": "fp1", "Unique ID": designator}
    base.update(props)
    return {
        "props": base,
        "altLibs": {"devices": [], "footprints": []},
        "pinInfoMap": {
            pin: {"name": pin, "number": pin, "net": net, "pinClass": "",
                  "pinDifferentialPairClass": "", "props": {"Pin Number": pin}}
            for pin, net in pin_net.items()
        },
    }


def test_identical_passes():
    a = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})})
    b = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})}, project_id="p2")
    r = nc.compare(a, b)
    assert r["counts"]["structural"] == 0
    assert r["counts"]["text"] == 0
    assert nc.verdict(r) == "PASS"


def test_project_id_is_ignored():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"})}, project_id="aaaa")
    b = make_netlist({"u1": comp("U1", {"1": "VCC"})}, project_id="bbbb")
    r = nc.compare(a, b)
    assert r["diffs"] == []
    assert nc.verdict(r) == "PASS"


def test_net_change_fails():
    a = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})})
    b = make_netlist({"u1": comp("U1", {"1": "+5V", "2": "GND"})})
    r = nc.compare(a, b)
    assert r["counts"]["structural"] == 1
    assert "pinInfoMap.1.net" in r["diffs"][0]["path"]
    assert nc.verdict(r) == "FAIL"


def test_missing_component_fails():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"}), "r1": comp("R1", {"1": "VCC"})})
    b = make_netlist({"u1": comp("U1", {"1": "VCC"})})
    r = nc.compare(a, b)
    assert nc.verdict(r) == "FAIL"
    assert any("r1" in d["path"] for d in r["diffs"])


def test_missing_pin_fails():
    a = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})})
    b = make_netlist({"u1": comp("U1", {"1": "VCC"})})
    r = nc.compare(a, b)
    assert r["counts"]["structural"] == 1
    assert nc.verdict(r) == "FAIL"


def test_identity_prop_change_is_structural():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"})})
    b = make_netlist({"u1": comp("U2", {"1": "VCC"})})
    r = nc.compare(a, b)
    assert r["counts"]["structural"] >= 1
    assert any(d["path"].endswith("props.Designator") for d in r["diffs"])
    assert nc.verdict(r) == "FAIL"


def test_encoding_artifact_passes_by_default():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="材质X7R")})
    b = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="\ufffd\ufffd\ufffd质X7R")})
    r = nc.compare(a, b)
    assert r["counts"]["text"] == 0
    assert r["counts"]["encoding_artifact"] == 1
    assert nc.verdict(r) == "PASS"


def test_encoding_artifact_fails_in_strict_mode():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="材质X7R")})
    b = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="\ufffd\ufffd\ufffd质X7R")})
    r = nc.compare(a, b)
    assert nc.verdict(r, strict=True) == "FAIL"


def test_real_text_change_fails():
    a = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="100nF")})
    b = make_netlist({"u1": comp("U1", {"1": "VCC"}, Description="220nF")})
    r = nc.compare(a, b)
    assert r["counts"]["encoding_artifact"] == 0
    assert nc.verdict(r) == "FAIL"


def test_nets_counted():
    a = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})})
    b = make_netlist({"u1": comp("U1", {"1": "VCC", "2": "GND"})})
    nc.compare(a, b)
    assert nc.nets_of(a) == {"VCC", "GND"}
