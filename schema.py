"""Intent schema (what humans write) and device schema (what templates read)."""
from enum import Enum
from ipaddress import IPv4Interface, IPv4Network
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Strict(BaseModel):
    # A misspelled key is an error, not silently ignored
    model_config = ConfigDict(extra="forbid")


# ---------- Intent: vendor-neutral, entered once ----------

class Vendor(str, Enum):
    EOS = "eos"
    JUNOS = "junos"


class Role(str, Enum):
    EDGE = "edge"
    BACKBONE = "backbone"


class Device(Strict):
    vendor: Vendor
    role: Role


# "device:port"
Endpoint = Annotated[str, StringConstraints(pattern=r"^[\w.-]+:[\w./-]+$")]


class Link(Strict):
    a: Endpoint
    b: Endpoint
    subnet: IPv4Network
    role: Role
    metric: int = Field(default=100, ge=1, le=16_777_214)

    @model_validator(mode="after")
    def must_be_p2p(self):
        if self.subnet.prefixlen != 31:
            raise ValueError(f"{self.subnet}: point-to-point links need a /31")
        return self


class Topology(Strict):
    devices: dict[str, Device]
    links: list[Link]

    @model_validator(mode="after")
    def check_references(self):
        """Rules that span several objects."""
        used_ports, used_subnets = set(), []
        for link in self.links:
            for end in (link.a, link.b):
                name = end.split(":")[0]
                if name not in self.devices:
                    raise ValueError(f"unknown device '{name}' in link end '{end}'")
                if end in used_ports:
                    raise ValueError(f"port '{end}' is used by two links")
                used_ports.add(end)
            if any(link.subnet.overlaps(s) for s in used_subnets):
                raise ValueError(f"subnet {link.subnet} is used twice")
            used_subnets.append(link.subnet)
        return self


# ---------- Device: derived by code, never typed by hand ----------

class Interface(Strict):
    name: str
    ip: IPv4Interface
    peer: str
    isis_metric: int
    mtu: int


class DeviceConfig(Strict):
    hostname: str
    vendor: Vendor
    interfaces: list[Interface] = Field(default_factory=list)
