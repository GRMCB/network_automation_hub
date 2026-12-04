"""Feature modules. Each turns the validated data for one device into one section of the
vendor-neutral device model. Adding a feature means adding a module and a template section.
"""
from dataclasses import dataclass

from ..layering import Resolved
from ..schema import Device, Inventory, ResolvedSettings
from ..sources import IPAM, KVStore


@dataclass
class BuildContext:
    name: str
    inventory: Inventory
    resolved: dict[str, Resolved]   # every device, since links need both ends
    ipam: IPAM
    kv: KVStore

    @property
    def device(self) -> Device:
        return self.inventory.devices[self.name]

    @property
    def settings(self) -> ResolvedSettings:
        return self.resolved[self.name].settings
