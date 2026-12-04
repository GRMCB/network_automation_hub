"""The Config Gen pipeline: load SoT, resolve layers, check, build device models, render."""
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from . import __version__
from .checks import check
from .layering import Resolved, ResolveError, resolve
from .loader import load_inventory, visible
from .modules import BuildContext, interfaces, routing, system
from .schema import DeviceConfig, Inventory
from .sources import IPAM, KVStore

TEMPLATES = Path(__file__).parent / "templates"


class BuildError(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@dataclass
class Build:
    inventory: Inventory
    resolved: dict[str, Resolved]
    devices: dict[str, DeviceConfig] = field(default_factory=dict)

    @property
    def warnings(self) -> list[str]:
        return [w for r in self.resolved.values() for w in r.warnings]


def prepare(sot_dir: Path, ipam: IPAM, kv: KVStore) -> Build:
    """Load, resolve and check everything. Raises before anything is rendered."""
    inv = load_inventory(sot_dir)
    resolved, errors = {}, []
    for name in inv.devices:
        try:
            resolved[name] = resolve(inv, name)
        except ResolveError as e:
            errors.append(str(e))
    if errors:
        raise BuildError(errors)
    errors = check(inv, resolved, ipam, kv)
    if errors:
        raise BuildError(errors)
    return Build(inv, resolved)


def generate(sot_dir: Path, ipam: IPAM, kv: KVStore) -> Build:
    build = prepare(sot_dir, ipam, kv)
    for name in sorted(build.inventory.devices):
        ctx = BuildContext(name, build.inventory, build.resolved, ipam, kv)
        groups, vrfs, nhs, edge = routing.bgp(ctx)
        lo = routing.loopback(ctx)
        ifaces = interfaces.build(ctx)
        build.devices[name] = DeviceConfig(
            hostname=name,
            vendor=ctx.settings.vendor,
            platform=ctx.settings.platform,
            role=ctx.device.role,
            site=ctx.device.site,
            system=system.build(ctx),
            loopback=lo,
            router_id=lo.ip,
            asn=ctx.settings.asn,
            lag_count=sum(1 for i in ifaces if i.members),
            interfaces=ifaces,
            isis=routing.isis(ctx),
            bgp_groups=groups,
            vrfs=vrfs,
            next_hop_self=nhs,
            edge_policy=edge,
        )
    return build


_env = Environment(
    loader=FileSystemLoader(TEMPLATES),
    trim_blocks=True, lstrip_blocks=True, undefined=StrictUndefined, keep_trailing_newline=True,
)


def render(cfg: DeviceConfig) -> str:
    data = cfg.model_dump(mode="json")
    return _env.get_template(f"{data['vendor']}/main.j2").render(data)


def _sha256(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def _git_commit(folder: Path) -> str | None:
    """The SoT's git commit, with '-dirty' if it has uncommitted changes; None outside git."""
    try:
        run = lambda *a: subprocess.run(["git", "-C", str(folder), *a], capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        sha = run("rev-parse", "HEAD")
        return sha + ("-dirty" if run("status", "--porcelain", "--", ".") else "")
    except (OSError, subprocess.SubprocessError):
        return None


def input_digest(sot_dir: Path, ipam_path: Path, kv_path: Path) -> str:
    """One hash over everything a build reads, so identical inputs give the same build id."""
    sot_dir = Path(sot_dir)
    files = [(f"sot/{f.relative_to(sot_dir)}", f) for f in visible(sot_dir.rglob("*.yml"))]
    files += [("ipam", Path(ipam_path)), ("kv", Path(kv_path))]
    files += [(f"templates/{f.relative_to(TEMPLATES)}", f) for f in sorted(TEMPLATES.rglob("*.j2"))]
    h = hashlib.sha256(__version__.encode())
    for label, f in files:   # labels, not absolute paths, so the id doesn't depend on where it runs
        h.update(label.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def publish(build: Build, outdir: Path, sot_dir: Path, ipam_path: Path, kv_path: Path) -> dict:
    """Write every device's model (.yml) and config (.cfg), plus manifest.json, then swap the
    whole folder into place, so readers never see half of one build and half of another."""
    outdir = Path(outdir)
    digest = input_digest(sot_dir, ipam_path, kv_path)
    manifest = {
        "build_id": digest[:12],
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "confgen_version": __version__,
        "sot_commit": _git_commit(Path(sot_dir)),
        "input_sha256": digest,
        "warnings": build.warnings,
        "devices": {},
    }
    staging = outdir.with_name(f".{outdir.name}.new")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name, cfg in build.devices.items():
        text = render(cfg)
        (staging / f"{name}.cfg").write_text(text)
        (staging / f"{name}.yml").write_text(yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False))
        manifest["devices"][name] = {
            "vendor": cfg.vendor.value, "role": cfg.role.value, "site": cfg.system.site,
            "config_sha256": _sha256(text),
        }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    # Group-writable, so the service user and CLI users in its group can replace each other's builds.
    # No setgid bit: the group is inherited from the data folder, and systemd's RestrictSUIDSGID
    # (set in deploy/confgen.service) refuses any chmod that includes it.
    os.chmod(staging, 0o775)
    for f in staging.iterdir():
        os.chmod(f, 0o664)

    old = outdir.with_name(f".{outdir.name}.old")
    shutil.rmtree(old, ignore_errors=True)
    if outdir.exists():
        outdir.rename(old)
    staging.rename(outdir)
    shutil.rmtree(old, ignore_errors=True)
    return manifest


def read_manifest(outdir: Path) -> dict | None:
    path = Path(outdir) / "manifest.json"
    return json.loads(path.read_text()) if path.is_file() else None
