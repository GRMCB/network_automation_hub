"""Schemas for the YAML source of truth (what people write) and the device model (what templates read).

Every model forbids unknown keys, so a misspelled key is an error instead of being silently ignored.
"""
from enum import Enum
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Name = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$")]
LinkId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")]
VrfName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")]
Port = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][\w./-]*$")]
KVKey = Annotated[str, StringConstraints(pattern=r"^[\w-]+(/[\w-]+)*$")]
Metric = Annotated[int, Field(ge=1, le=16_777_214)]
Mtu = Annotated[int, Field(ge=1280, le=9192)]
ASN = Annotated[int, Field(ge=1, le=4_294_967_294)]


class Vendor(str, Enum):
    JUNOS = "junos"


class Platform(str, Enum):
    PTX = "ptx"     # Junos OS Evolved
    MX = "mx"


class Role(str, Enum):
    BB = "bb"       # backbone: transit only; may host a route reflector
    BR = "br"       # PE: DC fabric hand-off and L3VPNs
    ER = "er"       # edge: transit and peering at a PoP


class SiteKind(str, Enum):
    DC = "dc"
    POP = "pop"


class LinkKind(str, Enum):
    SITE = "site"       # both ends in one site
    WAN = "wan"         # between two DCs
    UPLINK = "uplink"   # between a DC and a PoP


class PeerKind(str, Enum):
    FABRIC = "fabric"   # DC fabric, in a VRF, on BRs
    TRANSIT = "transit"
    IXP = "ixp"


ROLE_SITES = {Role.BB: SiteKind.DC, Role.BR: SiteKind.DC, Role.ER: SiteKind.POP}
PEER_ROLES = {PeerKind.FABRIC: Role.BR, PeerKind.TRANSIT: Role.ER, PeerKind.IXP: Role.ER}


# ---------- Layered settings: global -> role -> device overrides ----------
# Each nested block has a layer form (every field optional, so a layer can set part of it)
# and a resolved form (every field required, so a gap in the layers is an error).

class Services(Strict):
    """Keys into the KV datastore. Config Gen looks the values up at build time."""
    ntp: KVKey | None = None
    dns: KVKey | None = None
    tacacs: KVKey | None = None


class ResolvedServices(Strict):
    ntp: KVKey
    dns: KVKey
    tacacs: KVKey


class LinkMetricsLayer(Strict):
    site: Metric | None = None
    wan: Metric | None = None
    uplink: Metric | None = None


class LinkMetrics(Strict):
    site: Metric
    wan: Metric
    uplink: Metric


class SrLayer(Strict):
    srgb_start: Annotated[int, Field(ge=16, le=1_048_575)] | None = None
    srgb_range: Annotated[int, Field(ge=1, le=65_536)] | None = None


class Sr(Strict):
    srgb_start: int
    srgb_range: int


class BgpLayer(Strict):
    allow: list[IPv4Network] | None = None          # where route reflector clients may connect from
    add_path_send: Annotated[int, Field(ge=2, le=64)] | None = None


class Bgp(Strict):
    allow: list[IPv4Network]
    add_path_send: int


class EdgePolicyLayer(Strict):
    local_preference: dict[PeerKind, Annotated[int, Field(ge=0)]] | None = None
    max_prefix_length: Annotated[int, Field(ge=8, le=32)] | None = None
    public_prefixes: list[IPv4Network] | None = None   # what edge routers announce
    bogons: list[IPv4Network] | None = None            # rejected from transit and peers


class EdgePolicy(Strict):
    local_preference: dict[PeerKind, int]
    max_prefix_length: int
    public_prefixes: list[IPv4Network]
    bogons: list[IPv4Network]


class Vrf(Strict):
    id: Annotated[int, Field(ge=1, le=65_535)]       # used in the RD and the route target


class ExternalPort(Strict):
    """A port to something outside the backbone. Its address comes from IPAM."""
    kind: PeerKind
    vrf: VrfName | None = None
    mtu: Mtu | None = None

    @model_validator(mode="after")
    def vrf_matches_kind(self):
        if self.kind == PeerKind.FABRIC and not self.vrf:
            raise ValueError("a fabric port needs a vrf")
        if self.kind != PeerKind.FABRIC and self.vrf:
            raise ValueError(f"a {self.kind.value} port is in the global table, not a vrf")
        return self


class Settings(Strict):
    """One layer. Any layer may set any subset; later layers win, nested blocks merge key by key."""
    vendor: Vendor | None = None
    platform: Platform | None = None
    asn: ASN | None = None
    mtu: Mtu | None = None
    isis_area: Annotated[str, StringConstraints(pattern=r"^49\.\d{4}$")] | None = None
    link_metrics: LinkMetricsLayer | None = None
    sr: SrLayer | None = None
    bgp: BgpLayer | None = None
    services: Services | None = None
    vrfs: dict[VrfName, Vrf] | None = None
    external: dict[Port, ExternalPort] | None = None   # keyed by port; a layer gives each port in full
    edge_policy: EdgePolicyLayer | None = None


class ResolvedSettings(Strict):
    vendor: Vendor
    platform: Platform
    asn: ASN
    mtu: Mtu
    isis_area: str
    link_metrics: LinkMetrics
    sr: Sr
    bgp: Bgp
    services: ResolvedServices
    vrfs: dict[VrfName, Vrf] = Field(default_factory=dict)
    external: dict[Port, ExternalPort] = Field(default_factory=dict)
    edge_policy: EdgePolicy


class Override(Strict):
    """A device-level exception. It must say why, so overrides don't pile up unexplained."""
    reason: str = Field(min_length=10)
    settings: Settings


# ---------- Inventory: sites, devices and links ----------

class Site(Strict):
    kind: SiteKind
    number: Annotated[int, Field(ge=1, le=255)]     # loopbacks are 10.255.<number>.<n>
    peer_asns: dict[PeerKind, ASN] = Field(default_factory=dict)


class Device(Strict):
    role: Role
    site: Name
    route_reflector: bool = False
    overrides: list[Override] = Field(default_factory=list)

    @model_validator(mode="after")
    def reflectors_are_bb(self):
        if self.route_reflector and self.role != Role.BB:
            raise ValueError("only bb routers host route reflectors")
        return self


class Endpoint(Strict):
    device: Name
    port: Port
    members: list[Port] = Field(default_factory=list)   # for a bundle (aeN): its physical ports
    # Set only for an asymmetric link: overrides the link and device metric for this end.
    isis_metric: Metric | None = None

    @model_validator(mode="after")
    def bundle_members(self):
        bundle = self.port.startswith("ae")
        if bundle and not self.members:
            raise ValueError(f"{self.device} {self.port}: a bundle needs members")
        if self.members and not bundle:
            raise ValueError(f"{self.device} {self.port}: only an aeN port has members")
        return self

    def ports(self) -> list[str]:
        return [self.port, *self.members]


class Link(Strict):
    """Defined once with both ends; both interface configs are derived from it.

    Addressing is not here: IPAM owns it, keyed by the link id. The kind (site, wan or uplink)
    follows from the two ends' sites.
    """
    id: LinkId
    a: Endpoint
    b: Endpoint
    isis_metric: Metric | None = None
    mtu: Mtu | None = None  # required when the two devices' MTUs differ

    @model_validator(mode="after")
    def check_ends(self):
        if self.a.device == self.b.device:
            raise ValueError(f"link {self.id}: both ends are on {self.a.device}")
        if len(self.a.members) != len(self.b.members):
            raise ValueError(f"link {self.id}: the two ends have different numbers of bundle members")
        return self


class Inventory(Strict):
    """The whole YAML SoT, after loading sot/."""
    defaults: Settings
    roles: dict[Role, Settings] = Field(default_factory=dict)
    sites: dict[Name, Site]
    devices: dict[Name, Device]
    links: list[Link]

    @model_validator(mode="after")
    def check_references(self):
        """Rules that span several objects. Reports every problem, not just the first."""
        errors = []
        numbers = {}
        for name, site in self.sites.items():
            if site.number in numbers:
                errors.append(f"sites {numbers[site.number]} and {name} both have number {site.number}")
            numbers[site.number] = name
        for name, dev in self.devices.items():
            site = self.sites.get(dev.site)
            if site is None:
                errors.append(f"device {name}: unknown site '{dev.site}'")
            elif site.kind != ROLE_SITES[dev.role]:
                errors.append(f"device {name}: {dev.role.value} routers belong in a {ROLE_SITES[dev.role].value}, "
                              f"but {dev.site} is a {site.kind.value}")
        ids, ports = set(), {}
        for link in self.links:
            if link.id in ids:
                errors.append(f"link id '{link.id}' is defined twice")
            ids.add(link.id)
            for end in (link.a, link.b):
                if end.device not in self.devices:
                    errors.append(f"link {link.id}: unknown device '{end.device}'")
                for port in end.ports():
                    key = f"{end.device}:{port}"
                    if key in ports:
                        errors.append(f"port {key} is used by links {ports[key]} and {link.id}")
                    ports[key] = link.id
        if errors:
            raise ValueError("\n".join(errors))
        return self

    def links_of(self, device: str) -> list[Link]:
        return [l for l in self.links if device in (l.a.device, l.b.device)]

    def site_of(self, device: str) -> Site:
        return self.sites[self.devices[device].site]

    def link_kind(self, link: Link) -> LinkKind:
        a, b = self.devices[link.a.device].site, self.devices[link.b.device].site
        if a == b:
            return LinkKind.SITE
        kinds = {self.sites[a].kind, self.sites[b].kind}
        return LinkKind.UPLINK if SiteKind.POP in kinds else LinkKind.WAN

    def reflectors(self) -> list[str]:
        return sorted(n for n, d in self.devices.items() if d.route_reflector)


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
    mtu: int | None = None
    core: bool                       # a backbone link: IS-IS, MPLS and TI-LFA
    isis_metric: int | None = None
    link_id: str | None = None
    members: list[str] = Field(default_factory=list)
    vrf: str | None = None


class Isis(Strict):
    net: str
    node_index: int
    srgb_start: int
    srgb_range: int


class BgpNeighbor(Strict):
    address: IPv4Address


class BgpGroup(Strict):
    name: str
    type: Literal["internal", "external"]
    local_address: IPv4Address | None = None
    cluster: IPv4Address | None = None
    peer_as: int | None = None
    families: list[str]
    add_path_send: int | None = None
    add_path_receive: bool = False
    allow: list[IPv4Network] = Field(default_factory=list)
    import_policy: str | None = None
    export_policy: str | None = None
    neighbors: list[BgpNeighbor] = Field(default_factory=list)


class VrfConfig(Strict):
    name: str
    route_distinguisher: str
    target: str
    interfaces: list[str]
    bgp_groups: list[BgpGroup]


class EdgePolicyConfig(Strict):
    local_preference: dict[str, int]      # only the kinds this router peers with
    max_prefix_length: int
    public_prefixes: list[IPv4Network]
    bogons: list[IPv4Network]


class DeviceConfig(Strict):
    hostname: str
    vendor: Vendor
    platform: Platform
    role: Role
    site: str
    system: System
    loopback: IPv4Interface
    router_id: IPv4Address
    asn: int
    lag_count: int
    interfaces: list[Interface]
    isis: Isis
    bgp_groups: list[BgpGroup]
    vrfs: list[VrfConfig]
    next_hop_self: bool
    edge_policy: EdgePolicyConfig | None = None
