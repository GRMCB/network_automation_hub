"""Checks that need the resolved layers or the external sources of truth.

The schema already checked the YAML on its own. These run before any rendering and collect
every problem, so one build reports everything that needs fixing.
"""
from pydantic import ValidationError

from .layering import Resolved
from .schema import KV_SCHEMAS, Inventory
from .sources import IPAM, KVStore


def check(inv: Inventory, resolved: dict[str, Resolved], ipam: IPAM, kv: KVStore) -> list[str]:
    errors: list[str] = []

    for name, res in resolved.items():
        try:
            ipam.loopback(name)
        except LookupError as e:
            errors.append(str(e))
        for service, key in res.settings.services.model_dump().items():
            try:
                KV_SCHEMAS[service].model_validate(kv.get(key))
            except LookupError as e:
                errors.append(f"{name}: services.{service}: {e}")
            except ValidationError as e:
                errors.append(f"{name}: KV key '{key}' has the wrong shape for {service}: {e.errors()[0]['msg']}")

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
