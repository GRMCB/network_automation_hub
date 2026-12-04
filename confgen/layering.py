"""Merge settings layers: global, then role, then device overrides.

Each resolved value remembers which layer set it, so `confgen explain` can show why a device
has the value it has. An override that changes nothing is reported, since overrides should
only exist where a device really differs.
"""
from dataclasses import dataclass, field

from pydantic import ValidationError

from .schema import Inventory, ResolvedSettings, Settings


@dataclass
class Resolved:
    settings: ResolvedSettings
    sources: dict[str, str]                      # "services.ntp" -> "role:edge"
    warnings: list[str] = field(default_factory=list)


class ResolveError(Exception):
    pass


def merge(layers: list[tuple[str, dict]]) -> tuple[dict, dict[str, str], list[str]]:
    values: dict = {}
    sources: dict[str, str] = {}
    redundant: list[str] = []

    def walk(dst: dict, new: dict, prefix: str, layer: str) -> None:
        for key, val in new.items():
            path = f"{prefix}{key}"
            if isinstance(val, dict):
                walk(dst.setdefault(key, {}), val, f"{path}.", layer)
                continue
            if layer.startswith("override") and dst.get(key) == val:
                redundant.append(f"{path}={val!r} is already set by {sources[path]}")
            dst[key] = val
            sources[path] = layer

    for layer, data in layers:
        walk(values, data, "", layer)
    return values, sources, redundant


def resolve(inv: Inventory, name: str) -> Resolved:
    dev = inv.devices[name]
    layers = [
        ("global", inv.defaults.model_dump(mode="json", exclude_none=True)),
        (f"role:{dev.role.value}", inv.roles.get(dev.role, Settings()).model_dump(mode="json", exclude_none=True)),
    ]
    layers += [(f"override ({o.reason})", o.settings.model_dump(mode="json", exclude_none=True)) for o in dev.overrides]
    values, sources, redundant = merge(layers)
    try:
        settings = ResolvedSettings.model_validate(values)
    except ValidationError as e:
        missing = ", ".join(".".join(map(str, err["loc"])) for err in e.errors())
        raise ResolveError(f"{name}: no layer sets {missing}") from None
    warnings = [f"{name}: redundant override: {r}" for r in redundant]
    return Resolved(settings, sources, warnings)
