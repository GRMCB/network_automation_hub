"""Clients for the existing sources of truth that Config Gen reads but does not own.

Both are simulated with YAML files under sim/. In production these classes would call the
IPAM API and the KV datastore; the rest of Config Gen only sees the methods below.
"""
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path

import yaml


class IPAM:
    """Authoritative for addressing. Read-only: Config Gen never allocates."""

    def __init__(self, path: Path):
        data = yaml.safe_load(Path(path).read_text()) or {}
        self._loopbacks = {k: IPv4Interface(v) for k, v in (data.get("loopbacks") or {}).items()}
        self._links = {k: IPv4Network(v) for k, v in (data.get("links") or {}).items()}
        self._external = data.get("external") or {}

    def loopback(self, device: str) -> IPv4Interface:
        try:
            return self._loopbacks[device]
        except KeyError:
            raise LookupError(f"IPAM has no loopback for device '{device}'") from None

    def link_prefix(self, link_id: str) -> IPv4Network:
        try:
            return self._links[link_id]
        except KeyError:
            raise LookupError(f"IPAM has no prefix for link '{link_id}'") from None

    def external(self, device: str, port: str) -> tuple[IPv4Interface, IPv4Address]:
        """Our address and the peer's for a port to something outside the backbone.

        IPAM holds either a /31 (we take the lower address, the peer the higher) or, for a shared
        segment such as an IXP LAN or a provider-assigned /31, {address: <ours/len>, peer: <ip>}.
        """
        key = f"{device}:{port}"
        if key not in self._external:
            raise LookupError(f"IPAM has no address for external port {key}")
        value = self._external[key]
        try:
            if isinstance(value, str):
                net = IPv4Network(value)
                if net.prefixlen != 31:
                    raise ValueError(f"{value} is not a /31; give address and peer explicitly")
                low, high = net
                return IPv4Interface(f"{low}/31"), high
            ours, peer = IPv4Interface(value["address"]), IPv4Address(value["peer"])
        except (ValueError, KeyError, TypeError) as e:
            raise LookupError(f"IPAM entry for {key} is invalid: {e}") from None
        if peer not in ours.network or peer == ours.ip:
            raise LookupError(f"IPAM entry for {key}: peer {peer} is not another address in {ours.network}")
        return ours, peer


class KVStore:
    """Shared service values (TACACS, DNS, NTP servers) owned by other teams."""

    def __init__(self, path: Path):
        self._data = yaml.safe_load(Path(path).read_text()) or {}

    def get(self, key: str) -> dict:
        try:
            return self._data[key]
        except KeyError:
            raise LookupError(f"KV datastore has no key '{key}'") from None
