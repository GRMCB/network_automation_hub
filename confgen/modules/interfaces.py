"""Interfaces: backbone links (from links.yml) and external ports (from the layered settings).

For each end of a backbone link:
  address  - IPAM's /31 for the link id: the lower (even) address goes to end a, the higher to end b
  mtu      - the link's mtu if set, otherwise the device's layered mtu (checks ensure both ends agree)
  metric   - the end's isis_metric, else the link's, else the device's layered metric for the
             link's kind: site (both ends in one site), wan (DC to DC) or uplink (DC to PoP)
  label    - WAN links and uplinks start their description with the link id (A1, U3, ...)

External ports (DC fabric, transit, IXP) take their address and peer from IPAM.
"""
import re

from ..schema import Interface, LinkKind
from . import BuildContext


def natural(name: str) -> list:
    """Sort key: ae0 before et-0/0/2 before et-0/0/10 before lo0."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def build(ctx: BuildContext) -> list[Interface]:
    out = []
    for link in ctx.inventory.links_of(ctx.name):
        kind = ctx.inventory.link_kind(link)
        low, high = ctx.ipam.link_prefix(link.id)
        label = "" if kind == LinkKind.SITE else f"{link.id} "
        for me, peer, addr in ((link.a, link.b, low), (link.b, link.a, high)):
            if me.device != ctx.name:
                continue
            out.append(Interface(
                name=me.port,
                description=f"{label}to {peer.device} {peer.port}",
                ip=f"{addr}/31",
                mtu=link.mtu or ctx.settings.mtu,
                core=True,
                isis_metric=me.isis_metric or link.isis_metric or getattr(ctx.settings.link_metrics, kind.value),
                link_id=link.id,
                members=me.members,
            ))
    site = ctx.inventory.site_of(ctx.name)
    for port, ext in ctx.settings.external.items():
        ip, _peer = ctx.ipam.external(ctx.name, port)
        out.append(Interface(
            name=port,
            description=f"{ext.kind.value} AS{site.peer_asns[ext.kind]}",
            ip=ip,
            mtu=ext.mtu,
            core=False,
            vrf=ext.vrf,
        ))
    return sorted(out, key=lambda i: natural(i.name))
