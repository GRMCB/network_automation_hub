"""Loopback and IS-IS. The IS-IS NET is derived from the IPAM loopback, so it is never typed by hand."""
from ipaddress import IPv4Interface

from ..schema import Isis
from . import BuildContext


def loopback(ctx: BuildContext) -> IPv4Interface:
    return ctx.ipam.loopback(ctx.name)


def isis(ctx: BuildContext) -> Isis:
    # 10.255.0.1 -> 010255000001 -> 0102.5500.0001
    digits = "".join(f"{int(o):03d}" for o in str(loopback(ctx).ip).split("."))
    system_id = ".".join(digits[i:i + 4] for i in range(0, 12, 4))
    return Isis(instance=ctx.settings.isis_instance, net=f"{ctx.settings.isis_area}.{system_id}.00")
