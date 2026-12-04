"""Where Config Gen finds its inputs and how the API listens.

The CLI and the service read the same file, so on an installed host both act on the same data.
Search order: --config, $CONFGEN_CONFIG, ./confgen.toml, /etc/confgen/confgen.toml.
With no file, paths default to sot/, sim/ and out/ in the current folder.
Relative paths in a file are resolved against the file's folder.

    [paths]
    sot  = "/var/lib/confgen/sot"
    ipam = "/var/lib/confgen/sim/ipam.yml"
    kv   = "/var/lib/confgen/sim/kv.yml"
    out  = "/var/lib/confgen/out"

    [api]
    host = "127.0.0.1"
    port = 8080
    # token: set CONFGEN_API_TOKEN in the environment rather than here
"""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

SEARCH = [Path("confgen.toml"), Path("/etc/confgen/confgen.toml")]


class ConfigError(Exception):
    pass


@dataclass
class Config:
    sot: Path = Path("sot")
    ipam: Path = Path("sim/ipam.yml")
    kv: Path = Path("sim/kv.yml")
    out: Path = Path("out")
    host: str = "127.0.0.1"
    port: int = 8080
    api_token: str | None = None
    source: Path | None = None       # the file this came from, if any


def find(explicit: Path | None = None) -> Path | None:
    if explicit:
        if not explicit.is_file():
            raise ConfigError(f"config file not found: {explicit}")
        return explicit
    if env := os.environ.get("CONFGEN_CONFIG"):
        return find(Path(env))
    return next((p for p in SEARCH if p.is_file()), None)


def load(explicit: Path | None = None) -> Config:
    cfg = Config()
    path = find(explicit)
    if path:
        try:
            data = tomllib.loads(path.read_text())
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from None
        unknown = set(data) - {"paths", "api"}
        if unknown:
            raise ConfigError(f"{path}: unknown section(s): {', '.join(sorted(unknown))}")
        base = path.resolve().parent
        for key, val in data.get("paths", {}).items():
            if key not in ("sot", "ipam", "kv", "out"):
                raise ConfigError(f"{path}: unknown key paths.{key}")
            setattr(cfg, key, base / Path(val))
        api = data.get("api", {})
        for key in api:
            if key not in ("host", "port", "token"):
                raise ConfigError(f"{path}: unknown key api.{key}")
        cfg.host = api.get("host", cfg.host)
        cfg.port = int(api.get("port", cfg.port))
        cfg.api_token = api.get("token")
        cfg.source = path
    cfg.api_token = os.environ.get("CONFGEN_API_TOKEN", cfg.api_token) or None
    return cfg
