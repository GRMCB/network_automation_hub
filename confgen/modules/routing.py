"""Loopback, IS-IS with SR-MPLS, BGP and VRFs.

Nothing here is typed by hand per device: the NET and the SR node index come from the IPAM
loopback, and the BGP sessions come from the roles and the route reflectors in devices.yml.

  route reflector (bb)  RR-CLIENTS: every BR and ER (inet unicast with add-path, inet-vpn unicast)
                        RR-PEER: the other reflectors
  other bb              no BGP: forwards on labels only
  br                    IBGP to the reflectors (inet-vpn unicast); a VRF per vrf used by its
                        fabric ports, with eBGP to the fabric inside it
  er                    IBGP to the reflectors (inet unicast, add-path receive, next-hop self);
                        eBGP to transit and IXP peers with the edge import and export policies
"""
from collections import defaultdict
from ipaddress import IPv4Interface

from ..checks import node_index
from ..schema import BgpGroup, BgpNeighbor, EdgePolicyConfig, Isis, PeerKind, Role, VrfConfig
from . import BuildContext

GROUP_NAMES = {PeerKind.FABRIC: "FABRIC", PeerKind.TRANSIT: "TRANSIT", PeerKind.IXP: "IXP"}
EXPORT_PUBLIC = "EXPORT-PUBLIC"
NEXT_HOP_SELF = "NHS"


def import_policy(kind: PeerKind) -> str:
    return f"{GROUP_NAMES[kind]}-IN"


def loopback(ctx: BuildContext) -> IPv4Interface:
    return ctx.ipam.loopback(ctx.name)


def isis(ctx: BuildContext) -> Isis:
    lo = str(loopback(ctx).ip)
    # 10.255.1.1 -> 010255001001 -> 0102.5500.1001
    digits = "".join(f"{int(o):03d}" for o in lo.split("."))
    system_id = ".".join(digits[i:i + 4] for i in range(0, 12, 4))
    sr = ctx.settings.sr
    return Isis(
        net=f"{ctx.settings.isis_area}.{system_id}.00",
        node_index=node_index(ctx.inventory.site_of(ctx.name).number, int(lo.split(".")[3])),
        srgb_start=sr.srgb_start,
        srgb_range=sr.srgb_range,
    )


def _external(ctx: BuildContext) -> dict[PeerKind, list[tuple[str, object]]]:
    """External ports grouped by kind: {kind: [(port, peer address), ...]}."""
    out = defaultdict(list)
    for port, ext in sorted(ctx.settings.external.items()):
        out[ext.kind].append((port, ctx.ipam.external(ctx.name, port)[1]))
    return out


def bgp(ctx: BuildContext) -> tuple[list[BgpGroup], list[VrfConfig], bool, EdgePolicyConfig | None]:
    """Returns (global BGP groups, VRFs, next-hop-self, edge policy)."""
    me = loopback(ctx).ip
    role, inv, s = ctx.device.role, ctx.inventory, ctx.settings
    reflectors = [r for r in inv.reflectors()]
    rr_addresses = [BgpNeighbor(address=ctx.ipam.loopback(r).ip) for r in reflectors if r != ctx.name]
    groups: list[BgpGroup] = []
    vrfs: list[VrfConfig] = []
    edge = None
    site = inv.site_of(ctx.name)
    external = _external(ctx)

    if ctx.device.route_reflector:
        groups.append(BgpGroup(
            name="RR-CLIENTS", type="internal", local_address=me, cluster=me,
            families=["inet unicast", "inet-vpn unicast"], add_path_send=s.bgp.add_path_send,
            allow=s.bgp.allow,
        ))
        if rr_addresses:
            groups.append(BgpGroup(
                name="RR-PEER", type="internal", local_address=me,
                families=["inet unicast", "inet-vpn unicast"], neighbors=rr_addresses,
            ))

    if role == Role.BR:
        groups.append(BgpGroup(name="IBGP", type="internal", local_address=me,
                               families=["inet-vpn unicast"], neighbors=rr_addresses))
        by_vrf = defaultdict(list)
        for port, ext in sorted(s.external.items()):
            if ext.vrf:
                by_vrf[ext.vrf].append((port, ext))
        for name, ports in sorted(by_vrf.items()):
            vrf_id = s.vrfs[name].id
            sessions = defaultdict(list)
            for port, ext in ports:
                sessions[ext.kind].append(BgpNeighbor(address=ctx.ipam.external(ctx.name, port)[1]))
            vrfs.append(VrfConfig(
                name=name,
                route_distinguisher=f"{me}:{vrf_id}",
                target=f"target:{s.asn}:{vrf_id}",
                interfaces=[p for p, _ in ports],
                bgp_groups=[BgpGroup(name=GROUP_NAMES[k], type="external", peer_as=site.peer_asns[k],
                                     families=[], neighbors=n) for k, n in sorted(sessions.items())],
            ))

    if role == Role.ER:
        groups.append(BgpGroup(name="IBGP", type="internal", local_address=me, families=["inet unicast"],
                               add_path_receive=True, export_policy=NEXT_HOP_SELF, neighbors=rr_addresses))
        for kind in (PeerKind.TRANSIT, PeerKind.IXP):
            if kind in external:
                groups.append(BgpGroup(
                    name=GROUP_NAMES[kind], type="external", peer_as=site.peer_asns[kind], families=[],
                    import_policy=import_policy(kind), export_policy=EXPORT_PUBLIC,
                    neighbors=[BgpNeighbor(address=peer) for _, peer in external[kind]],
                ))
        p = s.edge_policy
        edge = EdgePolicyConfig(
            local_preference={k.value: v for k, v in p.local_preference.items() if k in external},
            max_prefix_length=p.max_prefix_length,
            public_prefixes=p.public_prefixes,
            bogons=p.bogons,
        )

    return groups, vrfs, role == Role.ER, edge
