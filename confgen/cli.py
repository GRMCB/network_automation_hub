"""Command line for Config Gen.

    confgen validate          check SoT, IPAM and KV references; render nothing
    confgen build             render and publish out/<device>.{cfg,yml} and out/manifest.json
    confgen explain bb2       show each resolved setting and the layer that set it
    confgen status            show the current published build
    confgen serve             run the HTTP API (see confgen/api.py for routes)

Paths and API settings come from confgen.toml (see confgen/config.py); flags override them.
"""
import argparse
import logging
import sys
from pathlib import Path

from pydantic import ValidationError

from . import __version__
from .config import ConfigError, load
from .generate import BuildError, generate, prepare, publish, read_manifest
from .loader import LoadError
from .sources import IPAM, KVStore


def _args(argv):
    p = argparse.ArgumentParser(prog="confgen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"confgen {__version__}")
    p.add_argument("-c", "--config", type=Path, help="config file (default: ./confgen.toml, then /etc/confgen/confgen.toml)")
    p.add_argument("--sot", type=Path, help="SoT directory")
    p.add_argument("--ipam", type=Path, help="simulated IPAM data")
    p.add_argument("--kv", type=Path, help="simulated KV datastore")
    p.add_argument("--out", type=Path, help="output directory")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="check everything without rendering")
    sub.add_parser("build", help="render and publish configs")
    e = sub.add_parser("explain", help="show where each setting of a device comes from")
    e.add_argument("device")
    sub.add_parser("status", help="show the current published build")
    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("--host", help="listen address (default from config: 127.0.0.1)")
    s.add_argument("--port", type=int, help="listen port (default from config: 8080)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = _args(argv)
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for key in ("sot", "ipam", "kv", "out"):
        if getattr(args, key):
            setattr(cfg, key, getattr(args, key))

    if args.cmd == "serve":
        return _serve(cfg, args.host or cfg.host, args.port or cfg.port)
    if args.cmd == "status":
        return _status(cfg)

    try:
        ipam, kv = IPAM(cfg.ipam), KVStore(cfg.kv)
        if args.cmd == "build":
            build = generate(cfg.sot, ipam, kv)
            m = publish(build, cfg.out, cfg.sot, cfg.ipam, cfg.kv)
            print(f"published build {m['build_id']} to {cfg.out}/: {', '.join(m['devices'])}")
        else:
            build = prepare(cfg.sot, ipam, kv)
            if args.cmd == "validate":
                print(f"ok: {len(build.inventory.devices)} devices, {len(build.inventory.links)} links")
            elif _explain(build, args.device):
                return 1
    except (LoadError, ValidationError, BuildError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"error: {e.strerror}: {e.filename}", file=sys.stderr)
        return 1
    for w in build.warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0


def _explain(build, device: str) -> int:
    if device not in build.resolved:
        print(f"error: unknown device '{device}'", file=sys.stderr)
        return 1
    res = build.resolved[device]
    values = res.settings.model_dump()
    for path, layer in sorted(res.sources.items()):
        value = values
        for part in path.split("."):
            value = value[part]
        print(f"{path:<16} {value!s:<16} from {layer}")
    return 0


def _status(cfg) -> int:
    m = read_manifest(cfg.out)
    print(f"config:  {cfg.source or '(none, using defaults)'}")
    print(f"sot:     {cfg.sot}")
    if not m:
        print(f"build:   none published in {cfg.out}/ (run: confgen build)")
        return 1
    print(f"build:   {m['build_id']}  built {m['built_at']}  sot commit {m['sot_commit'] or 'n/a'}")
    for name, d in m["devices"].items():
        print(f"  {name:<10} {d['vendor']:<6} {d['role']:<9} {d['site']:<6} sha256 {d['config_sha256'][:12]}")
    return 0


def _serve(cfg, host: str, port: int) -> int:
    import uvicorn

    from .api import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("confgen")
    if read_manifest(cfg.out) is None:
        # First start: publish a build so the API has something to serve. A failure is logged,
        # not fatal, so the service still comes up and reports it through /health and /build.
        try:
            m = publish(generate(cfg.sot, IPAM(cfg.ipam), KVStore(cfg.kv)), cfg.out, cfg.sot, cfg.ipam, cfg.kv)
            log.info("published initial build %s", m["build_id"])
        except Exception as e:
            log.error("initial build failed: %s", e)
    if not cfg.api_token and host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("listening on %s with no API token: anyone who can reach it can read configs", host)
    uvicorn.run(create_app(cfg), host=host, port=port, log_level="info")
    return 0
