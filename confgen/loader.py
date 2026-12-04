"""Load the YAML source of truth from a directory.

    sot/
      global.yml        layer 1: defaults for every device
      roles/<role>.yml  layer 2: one file per role (bb, br, er)
      sites.yml         DCs and PoPs: site number and peer ASNs
      devices.yml       devices, with layer 3: per-device overrides
      links.yml         each link once, with both ends
"""
from pathlib import Path

import yaml

from .schema import Inventory, Role


class LoadError(Exception):
    pass


def _read(path: Path):
    try:
        return yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise LoadError(f"missing SoT file: {path}") from None
    except yaml.YAMLError as e:
        raise LoadError(f"{path}: invalid YAML: {e}") from None


def visible(paths) -> list[Path]:
    """Skip hidden files such as editor swap files and macOS ._ copies."""
    return sorted(p for p in paths if not p.name.startswith("."))


def load_inventory(sot_dir: Path) -> Inventory:
    """Read sot_dir and validate it. Raises LoadError or pydantic.ValidationError."""
    sot_dir = Path(sot_dir)
    roles = {}
    for path in visible((sot_dir / "roles").glob("*.yml")):
        if path.stem not in {r.value for r in Role}:
            raise LoadError(f"{path}: '{path.stem}' is not a role ({', '.join(r.value for r in Role)})")
        roles[path.stem] = _read(path) or {}
    raw = {
        "defaults": _read(sot_dir / "global.yml") or {},
        "roles": roles,
        "sites": _read(sot_dir / "sites.yml") or {},
        "devices": _read(sot_dir / "devices.yml") or {},
        "links": _read(sot_dir / "links.yml") or [],
    }
    return Inventory.model_validate(raw)
