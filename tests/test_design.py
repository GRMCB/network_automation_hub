"""The generated configs must route the way the design says (Junos Backbone Design: 5 DCs, 5 PoPs).

These rebuild the IS-IS topology from the generated device models and run shortest-path first,
so a SoT change that breaks the design's ring behaviour fails here, before review.
"""
import heapq

import pytest

# Normal WAN link for each DC pair, and where each WAN link's pair goes when it fails.
NORMAL = {(1, 2): "A1", (1, 3): "B1", (1, 4): "B4", (1, 5): "A5", (2, 3): "A2",
          (2, 4): "B2", (2, 5): "B5", (3, 4): "A3", (3, 5): "B3", (4, 5): "A4"}
FAILOVER = {"A1": {"B4", "B2"}, "A2": {"B5", "B3"}, "A3": {"B1", "B4"}, "A4": {"B2", "B5"},
            "A5": {"B3", "B1"}, "B1": {"A1", "A2"}, "B2": {"A2", "A3"}, "B3": {"A3", "A4"},
            "B4": {"A4", "A5"}, "B5": {"A5", "A1"}}
PAIR = {link: pair for pair, link in NORMAL.items()}


@pytest.fixture(scope="module")
def topo(tmp_path_factory):
    from conftest import Repo
    build = Repo(tmp_path_factory.mktemp("design")).build()
    ends = {}
    for name, cfg in build.devices.items():
        for i in cfg.interfaces:
            if i.core:
                ends.setdefault(i.link_id, []).append((name, i.isis_metric))
    assert all(len(v) == 2 for v in ends.values())
    return build, ends


def spf(ends, src, dst, down_links=(), down_nodes=()):
    adj = {}
    for lid, ((a, ma), (b, mb)) in ends.items():
        if lid in down_links or a in down_nodes or b in down_nodes:
            continue
        adj.setdefault(a, []).append((b, ma, lid))
        adj.setdefault(b, []).append((a, mb, lid))
    best, queue = {src: 0}, [(0, src, [])]
    while queue:
        dist, node, path = heapq.heappop(queue)
        if node == dst:
            return dist, path
        for nb, w, lid in adj.get(node, []):
            if dist + w < best.get(nb, float("inf")):
                best[nb] = dist + w
                heapq.heappush(queue, (dist + w, nb, path + [lid]))
    raise AssertionError(f"{dst} unreachable from {src}")


def wan(path):
    return [l for l in path if l[0] in "AB" and l[1:].isdigit()]


def test_inventory_size(topo):
    build, ends = topo
    assert len(build.devices) == 30 and len(ends) == 50


@pytest.mark.parametrize("pair,link", NORMAL.items(), ids=[f"DC{a}-DC{b}" for a, b in NORMAL])
def test_each_dc_pair_uses_its_direct_link(topo, pair, link):
    dist, path = spf(topo[1], f"dc{pair[0]}-br1", f"dc{pair[1]}-br1")
    assert wan(path) == [link] and dist == 1020


@pytest.mark.parametrize("link,via", FAILOVER.items(), ids=list(FAILOVER))
def test_a_failed_wan_link_moves_to_the_other_ring_in_two_hops(topo, link, via):
    a, b = PAIR[link]
    dist, path = spf(topo[1], f"dc{a}-br1", f"dc{b}-br1", down_links={link})
    assert set(wan(path)) == via and dist == 2020


def test_bb_failure_falls_back_to_the_other_ring(topo):
    for dc in (2, 5):
        _, path = spf(topo[1], "dc1-br1", f"dc{dc}-br1", down_nodes={"dc1-bb1"})
        assert all(l.startswith("B") for l in wan(path))


def test_dc_traffic_never_transits_a_pop(topo):
    for a, b in NORMAL:
        for down in (None, *FAILOVER):
            _, path = spf(topo[1], f"dc{a}-br1", f"dc{b}-br2", down_links={down})
            assert not any(l.startswith("U") for l in path), (a, b, down)


def test_sr_labels_match_the_design(topo):
    build, _ = topo
    # SR label = SRGB start + node index; the design's example: dc2-br1 is 800211.
    labels = {n: c.isis.srgb_start + c.isis.node_index for n, c in build.devices.items()}
    assert labels["dc2-br1"] == 800211 and labels["pop1-er2"] == 801102
    assert len(set(labels.values())) == 30
