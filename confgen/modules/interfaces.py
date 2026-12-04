"""Point-to-point interfaces, derived from links. Addresses come from IPAM.

For each end of a link:
  address  - IPAM's /31 for the link id: the lower address goes to end a, the higher to end b
  mtu      - the link's mtu if set, otherwise the device's layered mtu (checks ensure both ends agree)
  metric   - the end's isis_metric, else the link's, else the device's layered isis_metric
"""
from ..schema import Interface
from . import BuildContext


def build(ctx: BuildContext) -> list[Interface]:
    out = []
    for link in ctx.inventory.links_of(ctx.name):
        low, high = ctx.ipam.link_prefix(link.id)
        for me, peer, addr in ((link.a, link.b, low), (link.b, link.a, high)):
            if me.device != ctx.name:
                continue
            out.append(Interface(
                name=me.port,
                description=f"to {peer.device} {peer.port}",
                ip=f"{addr}/31",
                mtu=link.mtu or ctx.settings.mtu,
                isis_metric=me.isis_metric or link.isis_metric or ctx.settings.isis_metric,
                link_id=link.id,
            ))
    return sorted(out, key=lambda i: i.name)
