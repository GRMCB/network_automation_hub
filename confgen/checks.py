"""Checks that need the resolved layers or the external sources of truth.

The schema already checked the YAML on its own. These run before any rendering and collect
every problem, so one build reports everything that needs fixing.
"""
from pydantic import ValidationError

from .layering import Resolved
from .schema import KV_SCHEMAS, PEER_ROLES, Inventory, Role
from .sources import IPAM, KVStore


def node_index(site_number: int, loopback_last_octet: int) -> int:
    """SR node index: site x 100 plus the last loopback octet (dc1-br1 = 111, pop1-er2 = 1102)."""
    return site_number * 100 + loopback_last_octet


def check(inv: Inventory, resolved: dict[str, Resolved], ipam: IPAM, kv: KVStore) -> list[str]:
    errors: list[str] = []
    indexes: dict[int, str] = {}
    link_ports = {(end.device, p) for l in inv.links for end in (l.a, l.b) for p in end.ports()}

    if not inv.reflectors() and any(d.role in (Role.BR, Role.ER) for d in inv.devices.values()):
        errors.append("no route reflector: set route_reflector: true on at least one bb router")

    for name, res in resolved.items():
        s = res.settings
        site = inv.site_of(name)

        # Loopback: from IPAM, following 10.255.<site>.<n>; it sets the NET and the SR index.
        try:
            lo = ipam.loopback(name)
            octets = str(lo.ip).split(".")
            if lo.network.prefixlen != 32:
                errors.append(f"{name}: IPAM loopback {lo} is not a /32")
            elif int(octets[2]) != site.number:
                errors.append(f"{name}: IPAM loopback {lo.ip} is not in site {inv.devices[name].site}'s "
                              f"range (third octet should be {site.number})")
            else:
                idx = node_index(site.number, int(octets[3]))
                if idx >= s.sr.srgb_range:
                    errors.append(f"{name}: SR node index {idx} does not fit the SRGB range {s.sr.srgb_range}")
                if idx in indexes:
                    errors.append(f"{name}: SR node index {idx} is already used by {indexes[idx]}")
                indexes[idx] = name
        except LookupError as e:
            errors.append(str(e))

        for service, key in s.services.model_dump().items():
            try:
                KV_SCHEMAS[service].model_validate(kv.get(key))
            except LookupError as e:
                errors.append(f"{name}: services.{service}: {e}")
            except ValidationError as e:
                errors.append(f"{name}: KV key '{key}' has the wrong shape for {service}: {e.errors()[0]['msg']}")

        for port, ext in s.external.items():
            where = f"{name} {port} ({ext.kind.value})"
            if (name, port) in link_ports:
                errors.append(f"{where}: the port is also used by a backbone link")
            if PEER_ROLES[ext.kind] != inv.devices[name].role:
                errors.append(f"{where}: only {PEER_ROLES[ext.kind].value} routers have {ext.kind.value} ports")
            if ext.kind not in site.peer_asns:
                errors.append(f"{where}: site {inv.devices[name].site} has no peer_asns.{ext.kind.value}")
            if ext.vrf and ext.vrf not in s.vrfs:
                errors.append(f"{where}: unknown vrf '{ext.vrf}'")
            if ext.kind not in s.edge_policy.local_preference and ext.kind.value != "fabric":
                errors.append(f"{where}: edge_policy.local_preference has no value for {ext.kind.value}")
            try:
                ipam.external(name, port)
            except LookupError as e:
                errors.append(str(e))

    for link in inv.links:
        try:
            prefix = ipam.link_prefix(link.id)
            if prefix.prefixlen != 31:
                errors.append(f"link {link.id}: IPAM prefix {prefix} is not a /31")
        except LookupError as e:
            errors.append(str(e))
        if link.mtu is None:
            a, b = (resolved[end.device].settings.mtu for end in (link.a, link.b))
            if a != b:
                errors.append(
                    f"link {link.id}: {link.a.device} has mtu {a} but {link.b.device} has {b}; "
                    "set mtu on the link explicitly"
                )
    return errors
