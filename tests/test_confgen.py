import pytest
from pydantic import ValidationError

from confgen.generate import BuildError, render

from conftest import ROOT


def iface(build, device, name):
    return next(i for i in build.devices[device].interfaces if i.name == name)


def text(build, device):
    return render(build.devices[device])


def test_committed_output_is_up_to_date(repo):
    """out/ is reviewed in Git, so it must match what the SoT generates today."""
    build = repo.build()
    for name, cfg in build.devices.items():
        assert (ROOT / "out" / f"{name}.cfg").read_text() == render(cfg), f"run: confgen build ({name})"


# ---------- layering ----------

def test_layers_apply_in_order_and_record_their_source(repo):
    res = repo.build().resolved
    assert res["dc1-bb1"].settings.platform.value == "ptx" and res["dc1-bb1"].sources["platform"] == "role:bb"
    assert res["dc1-br1"].settings.platform.value == "mx"
    assert res["dc1-bb1"].sources["link_metrics.wan"] == "global"
    assert res["dc1-br1"].sources["external.et-0/1/0.kind"] == "role:br"


def test_override_changes_one_key_and_keeps_its_siblings(repo):
    repo.edit("sot/devices.yml", lambda d: d["dc2-bb1"].update(overrides=[
        {"reason": "DC2 fibre is longer: higher WAN cost", "settings": {"link_metrics": {"wan": 1500}}}]))
    res = repo.build().resolved["dc2-bb1"]
    assert res.settings.link_metrics.wan == 1500 and res.sources["link_metrics.wan"].startswith("override")
    assert res.settings.link_metrics.uplink == 5000


def test_override_without_reason_is_rejected(repo):
    repo.edit("sot/devices.yml", lambda d: d["dc1-bb1"].update(overrides=[{"settings": {"mtu": 9000}}]))
    with pytest.raises(ValidationError, match="reason"):
        repo.build()


def test_redundant_override_warns(repo):
    repo.edit("sot/devices.yml", lambda d: d["dc1-bb1"].update(
        overrides=[{"reason": "copied from an old device", "settings": {"platform": "ptx"}}]))
    assert any("redundant override: platform='ptx' is already set by role:bb" in w for w in repo.build().warnings)


def test_a_setting_no_layer_provides_is_an_error(repo):
    repo.edit("sot/roles/bb.yml", lambda d: d.pop("platform"))
    with pytest.raises(BuildError, match="no layer sets platform"):
        repo.build()


# ---------- schema and cross-references ----------

def test_misspelled_key_is_an_error(repo):
    repo.edit("sot/devices.yml", lambda d: d["dc1-bb1"].update(rol="bb"))
    with pytest.raises(ValidationError, match="rol"):
        repo.build()


def test_cross_reference_errors_are_all_reported(repo):
    def break_links(links):
        links.append({"id": "A1", "a": {"device": "dc1-bb1", "port": "et-0/0/4"}, "b": {"device": "dc9-bb1", "port": "x1"}})
    repo.edit("sot/links.yml", break_links)
    with pytest.raises(ValidationError) as e:
        repo.build()
    msg = str(e.value)
    assert "defined twice" in msg and "unknown device 'dc9-bb1'" in msg and "port dc1-bb1:et-0/0/4 is used" in msg


def test_bundle_member_reuse_is_caught(repo):
    repo.edit("sot/links.yml", lambda links: links.append(
        {"id": "X1", "a": {"device": "dc1-bb1", "port": "et-0/0/0"}, "b": {"device": "dc2-bb1", "port": "et-0/0/9"}}))
    with pytest.raises(ValidationError, match="port dc1-bb1:et-0/0/0 is used"):
        repo.build()


def test_role_must_match_site_kind(repo):
    repo.edit("sot/devices.yml", lambda d: d["pop1-er1"].update(site="dc1"))
    with pytest.raises(ValidationError, match="er routers belong in a pop"):
        repo.build()


def test_route_reflector_must_be_bb(repo):
    repo.edit("sot/devices.yml", lambda d: d["dc1-br1"].update(route_reflector=True))
    with pytest.raises(ValidationError, match="only bb routers host route reflectors"):
        repo.build()


def test_fabric_port_needs_a_vrf(repo):
    repo.edit("sot/roles/br.yml", lambda d: d["external"]["et-0/1/0"].pop("vrf"))
    with pytest.raises(ValidationError, match="a fabric port needs a vrf"):
        repo.build()


# ---------- external sources of truth ----------

def test_link_missing_from_ipam(repo):
    repo.edit("sim/ipam.yml", lambda d: d["links"].pop("B3"))
    with pytest.raises(BuildError, match="IPAM has no prefix for link 'B3'"):
        repo.build()


def test_ipam_prefix_must_be_31(repo):
    repo.edit("sim/ipam.yml", lambda d: d["links"].update({"B3": "10.1.0.12/30"}))
    with pytest.raises(BuildError, match="not a /31"):
        repo.build()


def test_loopback_must_be_in_its_site_range(repo):
    repo.edit("sim/ipam.yml", lambda d: d["loopbacks"].update({"dc2-br1": "10.255.3.11/32"}))
    with pytest.raises(BuildError, match="third octet should be 2"):
        repo.build()


def test_external_port_needs_an_ipam_address(repo):
    repo.edit("sim/ipam.yml", lambda d: d["external"].pop("pop3-er2:et-0/1/1"))
    with pytest.raises(BuildError, match="no address for external port pop3-er2:et-0/1/1"):
        repo.build()


def test_missing_kv_key(repo):
    repo.edit("sot/global.yml", lambda d: d["services"].update(tacacs="tacacs/nowhere"))
    with pytest.raises(BuildError, match="no key 'tacacs/nowhere'"):
        repo.build()


def test_kv_values_flow_into_config(repo):
    repo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))
    assert "set system ntp server 10.99.0.1" in text(repo.build(), "dc1-bb1")


def test_no_route_reflector_is_an_error(repo):
    repo.edit("sot/devices.yml", lambda d: [v.pop("route_reflector", None) for v in d.values()])
    with pytest.raises(BuildError, match="no route reflector"):
        repo.build()


# ---------- generated config ----------

def test_both_ends_derived_from_one_link(repo):
    build = repo.build()
    a, b = iface(build, "dc1-bb1", "et-0/0/4"), iface(build, "dc2-bb1", "et-0/0/5")
    assert (str(a.ip), str(b.ip)) == ("10.1.0.0/31", "10.1.0.1/31")
    assert a.description == "A1 to dc2-bb1 et-0/0/5" and b.description == "A1 to dc1-bb1 et-0/0/4"


def test_metric_follows_link_kind(repo):
    build = repo.build()
    assert iface(build, "dc1-bb1", "ae0").isis_metric == 10           # site
    assert iface(build, "dc1-bb1", "et-0/0/4").isis_metric == 1000    # wan
    assert iface(build, "dc1-bb1", "et-0/0/6").isis_metric == 5000    # uplink


def test_metric_precedence_end_then_link_then_kind(repo):
    def edit(links):
        a1 = next(l for l in links if l["id"] == "A1")
        a1["isis_metric"] = 1200
        a1["b"]["isis_metric"] = 1300
    repo.edit("sot/links.yml", edit)
    build = repo.build()
    assert iface(build, "dc1-bb1", "et-0/0/4").isis_metric == 1200
    assert iface(build, "dc2-bb1", "et-0/0/5").isis_metric == 1300


def test_bundle_on_ptx(repo):
    t = text(repo.build(), "dc1-bb1")
    assert "set chassis aggregated-devices ethernet device-count 1" in t
    assert "set interfaces et-0/0/0 ether-options 802.3ad ae0" in t
    assert "set interfaces ae0 aggregated-ether-options lacp active" in t


def test_bundle_member_syntax_follows_platform(repo):
    repo.edit("sot/roles/bb.yml", lambda d: d.update(platform="mx"))
    assert "set interfaces et-0/0/0 gigether-options 802.3ad ae0" in text(repo.build(), "dc1-bb1")


def test_isis_net_and_sr_index_from_loopback(repo):
    isis = repo.build().devices["pop1-er2"].isis
    assert isis.net == "49.0001.0102.5501.1002.00" and isis.node_index == 1102


def test_only_reflectors_run_bgp_among_bb_routers(repo):
    build = repo.build()
    assert [g.name for g in build.devices["dc1-bb1"].bgp_groups] == ["RR-CLIENTS", "RR-PEER"]
    assert build.devices["dc1-bb2"].bgp_groups == []
    t = text(build, "dc3-bb2")
    assert "set protocols bgp group RR-PEER neighbor 10.255.1.1" in t
    assert "set protocols bgp group RR-CLIENTS cluster 10.255.3.2" in t


def test_br_vrf(repo):
    t = text(repo.build(), "dc4-br2")
    assert "set routing-instances PROD route-distinguisher 10.255.4.12:100" in t
    assert "set routing-instances PROD protocols bgp group FABRIC peer-as 65104" in t
    assert "set routing-instances PROD protocols bgp group FABRIC neighbor 172.16.4.5" in t
    assert "set protocols bgp group IBGP family inet-vpn unicast" in t


def test_edge_router_bgp_and_policy(repo):
    t = text(repo.build(), "pop2-er1")
    assert "set protocols bgp group IBGP export NHS" in t
    assert "set protocols bgp group TRANSIT neighbor 198.51.100.4" in t
    assert "set protocols bgp group IXP neighbor 203.0.113.33" in t
    assert "set policy-options policy-statement IXP-IN term ACCEPT then local-preference 200" in t
    assert "set routing-options static route 192.0.2.0/24 discard" in t


def test_external_ports_are_not_in_isis_or_mpls(repo):
    t = text(repo.build(), "pop1-er1")
    assert "isis interface et-0/1/0" not in t and "mpls interface et-0/1/1" not in t
