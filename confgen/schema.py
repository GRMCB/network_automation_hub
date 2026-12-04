"""Schemas for the YAML source of truth (what people write) and the device model (what templates read).

Every model forbids unknown keys, so a misspelled key is an error instead of being silently ignored.
"""
from enum import Enum
from ipaddress import IPv4Address, IPv4Interface
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Name = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$")]
Port = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][\w./-]*$")]
KVKey = Annotated[str, StringConstraints(pattern=r"^[\w-]+(/[\w-]+)*$")]
Metric = Annotated[int, Field(ge=1, le=16_777_214)]
Mtu = Annotated[int, Field(ge=1280, le=9192)]


class Vendor(str, Enum):
    EOS = "eos"
    JUNOS = "junos"


class Role(str, Enum):
    BACKBONE = "backbone"
    EDGE = "edge"


# ---------- Layered settings: global -> role -> device overrides ----------

class Services(Strict):
    """Keys into the KV datastore. Config Gen looks the values up at build time."""
    ntp: KVKey | None = None
    dns: KVKey | None = None
    tacacs: KVKey | None = None


class Settings(Strict):
    """One layer. Any layer may set any subset; later layers win."""
    mtu: Mtu | None = None
    isis_metric: Metric | None = None
    isis_instance: Name | None = None
    isis_area: Annotated[str, StringConstraints(pattern=r"^49\.\d{4}$")] | None = None
    services: Services | None = None


class ResolvedServices(Strict):
    ntp: KVKey
    dns: KVKey
    tacacs: KVKey


class ResolvedSettings(Strict):
    """All layers merged. Every field is required, so a gap in the layers is an error."""
    mtu: Mtu
    isis_metric: Metric
    isis_instance: Name
    isis_area: str
    services: ResolvedServices


class Override(Strict):
    """A device-level exception. It must say why, so overrides don't pile up unexplained."""
    reason: str = Field(min_length=10)
    settings: Settings


# ---------- Inventory: devices and links ----------

class Device(Strict):
    vendor: Vendor
    role: Role
    site: Name
    overrides: list[Override] = Field(default_factory=list)


class Endpoint(Strict):
    device: Name
    port: Port
    # Set only for an asymmetric link: overrides the link and device metric for this end.
    isis_metric: Metric | None = None


class Link(Strict):
    """Defined once with both ends; both interface configs are derived from it.

    Addressing is not here: IPAM owns it, keyed by the link id.
    """
    id: Name
    a: Endpoint
    b: Endpoint
    isis_metric: Metric | None = None
    mtu: Mtu | None = None  # required when the two devices' MTUs differ

    @model_validator(mode="after")
    def distinct_ends(self):
        if self.a.device == self.b.device:
            raise ValueError(f"link {self.id}: both ends are on {self.a.device}")
        return self


class Inventory(Strict):
    """The whole YAML SoT, after loading sot/."""
    defaults: Settings
    roles: dict[Role, Settings] = Field(default_factory=dict)
    devices: dict[Name, Device]
    links: list[Link]

    @model_validator(mode="after")
    def check_references(self):
        """Rules that span several objects. Reports every problem, not just the first."""
        errors, ids, ports = [], set(), {}
        for link in self.links:
            if link.id in ids:
                errors.append(f"link id '{link.id}' is defined twice")
            ids.add(link.id)
            for end in (link.a, link.b):
                if end.device not in self.devices:
                    errors.append(f"link {link.id}: unknown device '{end.device}'")
                key = f"{end.device}:{end.port}"
                if key in ports:
                    errors.append(f"port {key} is used by links {ports[key]} and {link.id}")
                ports[key] = link.id
        if errors:
            raise ValueError("\n  ".join(errors))
        return self

    def links_of(self, device: str) -> list[Link]:
        return [l for l in self.links if device in (l.a.device, l.b.device)]


# ---------- Values read from the KV datastore ----------

class ServerList(Strict):
    servers: list[IPv4Address] = Field(min_length=1)


class DnsService(ServerList):
    domain: str


KV_SCHEMAS: dict[str, type[Strict]] = {"ntp": ServerList, "dns": DnsService, "tacacs": ServerList}


# ---------- Device model: derived by code, never typed by hand ----------

class System(Strict):
    hostname: str
    site: str
    domain: str
    dns_servers: list[IPv4Address]
    ntp_servers: list[IPv4Address]
    tacacs_servers: list[IPv4Address]


class Interface(Strict):
    name: str
    description: str
    ip: IPv4Interface
    mtu: int
    isis_metric: int
    link_id: str


class Isis(Strict):
    instance: str
    net: str


class DeviceConfig(Strict):
    hostname: str
    vendor: Vendor
    role: Role
    system: System
    loopback: IPv4Interface
    interfaces: list[Interface]
    isis: Isis
