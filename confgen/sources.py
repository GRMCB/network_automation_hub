"""Clients for the existing sources of truth that Config Gen reads but does not own.

Both are simulated with YAML files under sim/. In production these classes would call the
IPAM API and the KV datastore; the rest of Config Gen only sees the methods below.
"""
from ipaddress import IPv4Interface, IPv4Network
from pathlib import Path

import yaml


class IPAM:
    """Authoritative for addressing. Read-only: Config Gen never allocates."""

    def __init__(self, path: Path):
        data = yaml.safe_load(Path(path).read_text()) or {}
        self._loopbacks = {k: IPv4Interface(v) for k, v in (data.get("loopbacks") or {}).items()}
        self._links = {k: IPv4Network(v) for k, v in (data.get("links") or {}).items()}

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


class KVStore:
    """Shared service values (TACACS, DNS, NTP servers) owned by other teams."""

    def __init__(self, path: Path):
        self._data = yaml.safe_load(Path(path).read_text()) or {}

    def get(self, key: str) -> dict:
        try:
            return self._data[key]
        except KeyError:
            raise LookupError(f"KV datastore has no key '{key}'") from None
