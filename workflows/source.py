"""Where a workflow gets the intended configs: the Config Gen API, or a local render.

Fetching from the API pins one build: every config must come from the same build id and match
the sha256 in that build's manifest, or the workflow refuses to run.
"""
import hashlib
import json
import urllib.error
import urllib.request
from email.message import Message

from confgen.config import Config
from confgen.generate import generate, render
from confgen.sources import IPAM, KVStore


class SourceError(Exception):
    pass


def _get(url: str, token: str | None) -> tuple[bytes, Message]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.read(), resp.headers   # case-insensitive lookups
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise SourceError(f"GET {url}: HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise SourceError(f"GET {url}: {e.reason}") from None


def from_api(base: str, token: str | None = None) -> tuple[str, dict[str, str]]:
    """Return (build_id, {host: config}) from a running `confgen serve`."""
    base = base.rstrip("/")
    body, _ = _get(f"{base}/devices", token)
    listing = json.loads(body)
    build_id, configs = listing["build_id"], {}
    for host, info in listing["devices"].items():
        body, headers = _get(f"{base}/devices/{host}/config", token)
        if headers.get("X-Build-Id") != build_id:
            raise SourceError(f"{host}: build changed from {build_id} to {headers.get('X-Build-Id')} while fetching; retry")
        if hashlib.sha256(body).hexdigest() != info["config_sha256"]:
            raise SourceError(f"{host}: config does not match the sha256 in build {build_id}")
        configs[host] = body.decode()
    return build_id, configs


def from_local(cfg: Config) -> tuple[str, dict[str, str]]:
    """Render in-process from the SoT, without publishing."""
    build = generate(cfg.sot, IPAM(cfg.ipam), KVStore(cfg.kv))
    return "local", {name: render(c) for name, c in build.devices.items()}
