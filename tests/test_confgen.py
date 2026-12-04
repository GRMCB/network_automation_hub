import pytest
from pydantic import ValidationError

from confgen.generate import BuildError, render
from confgen.layering import ResolveError

from conftest import ROOT


def iface(build, device, name):
    return next(i for i in build.devices[device].interfaces if i.name == name)


def test_committed_output_is_up_to_date(repo):
    """out/ is reviewed in Git, so it must match what the SoT generates today."""
    build = repo.build()
    for name, cfg in build.devices.items():
        assert (ROOT / "out" / f"{name}.cfg").read_text() == render(cfg), f"run: python -m confgen build ({name})"


# ---------- layering ----------

def test_layers_apply_in_order_and_record_their_source(repo):
    res = repo.build().resolved
    assert res["bb1"].settings.isis_metric == 10 and res["bb1"].sources["isis_metric"] == "role:backbone"
    assert res["edge1"].settings.isis_metric == 1000
    assert res["bb1"].settings.mtu == 9192 and res["bb1"].sources["mtu"] == "global"
    assert res["edge2"].settings.services.ntp == "ntp/emea"
    assert res["edge2"].sources["services.ntp"].startswith("override")
    assert res["edge2"].settings.services.dns == "dns/global"  # siblings of an overridden key survive


def test_override_without_reason_is_rejected(repo):
    repo.edit("sot/devices.yml", lambda d: d["edge1"].update(overrides=[{"settings": {"mtu": 9000}}]))
    with pytest.raises(ValidationError, match="reason"):
        repo.build()


def test_redundant_override_warns(repo):
    repo.edit("sot/devices.yml", lambda d: d["edge1"].update(
        overrides=[{"reason": "copied from an old device", "settings": {"isis_metric": 1000}}]))
    assert any("redundant override: isis_metric=1000 is already set by role:edge" in w for w in repo.build().warnings)


def test_a_setting_no_layer_provides_is_an_error(repo):
    repo.edit("sot/global.yml", lambda d: d.pop("isis_instance"))
    with pytest.raises(BuildError, match="no layer sets isis_instance"):
        repo.build()


# ---------- schema and cross-references ----------

def test_misspelled_key_is_an_error(repo):
    repo.edit("sot/devices.yml", lambda d: d["bb1"].update(vendr="eos"))
    with pytest.raises(ValidationError, match="vendr"):
        repo.build()


def test_cross_reference_errors_are_all_reported(repo):
    def break_links(links):
        links.append({"id": "bb1-bb2", "a": {"device": "bb1", "port": "Ethernet1"}, "b": {"device": "bb9", "port": "x1"}})
    repo.edit("sot/links.yml", break_links)
    with pytest.raises(ValidationError) as e:
        repo.build()
    msg = str(e.value)
    assert "defined twice" in msg and "unknown device 'bb9'" in msg and "port bb1:Ethernet1 is used" in msg


# ---------- external sources of truth ----------

def test_link_missing_from_ipam(repo):
    repo.edit("sim/ipam.yml", lambda d: d["links"].pop("bb2-edge1"))
    with pytest.raises(BuildError, match="IPAM has no prefix for link 'bb2-edge1'"):
        repo.build()


def test_ipam_prefix_must_be_31(repo):
    repo.edit("sim/ipam.yml", lambda d: d["links"].update({"bb2-edge1": "10.0.1.0/30"}))
    with pytest.raises(BuildError, match="not a /31"):
        repo.build()


def test_missing_kv_key(repo):
    repo.edit("sot/global.yml", lambda d: d["services"].update(tacacs="tacacs/nowhere"))
    with pytest.raises(BuildError, match="no key 'tacacs/nowhere'"):
        repo.build()


def test_kv_values_flow_into_config(repo):
    repo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))
    assert "ntp server 10.99.0.1" in render(repo.build().devices["bb1"])


# ---------- links ----------

def test_both_ends_derived_from_one_link(repo):
    build = repo.build()
    a, b = iface(build, "bb1", "Ethernet1"), iface(build, "bb2", "et-0/0/0")
    assert (str(a.ip), str(b.ip)) == ("10.0.0.0/31", "10.0.0.1/31")
    assert a.description == "to bb2 et-0/0/0" and b.description == "to bb1 Ethernet1"


def test_metric_precedence_end_then_link_then_device(repo):
    build = repo.build()
    assert iface(build, "edge2", "Ethernet2").isis_metric == 2000   # end
    assert iface(build, "bb1", "Ethernet3").isis_metric == 10       # device (backbone role)
    assert iface(build, "bb1", "Ethernet1").isis_metric == 50       # link
    assert iface(build, "edge1", "et-0/0/0").isis_metric == 1000    # device (edge role)


def test_mtu_mismatch_needs_explicit_link_mtu(repo):
    repo.edit("sot/devices.yml", lambda d: d["edge1"].update(
        overrides=[{"reason": "older line cards cap jumbo frames", "settings": {"mtu": 9000}}]))
    with pytest.raises(BuildError, match="link bb1-edge1: bb1 has mtu 9192 but edge1 has 9000"):
        repo.build()


def test_junos_interface_mtu_adds_ethernet_header(repo):
    text = render(repo.build().devices["bb2"])
    assert "set interfaces et-0/0/0 mtu 9206" in text and "family inet mtu 9192" in text


def test_isis_net_derived_from_loopback(repo):
    assert repo.build().devices["edge2"].isis.net == "49.0001.0102.5500.1002.00"


def test_hidden_files_in_the_sot_are_ignored(repo):
    (repo.path / "sot/roles/._backbone.yml").write_bytes(b"\x00\x05\x16\x07 not yaml")
    assert repo.build().resolved["bb1"].settings.isis_metric == 10
