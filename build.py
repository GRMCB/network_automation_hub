"""Load intent, validate it, and derive the per-device view."""
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import ValidationError

from schema import DeviceConfig, Interface, Role, Topology

# Standards live in one place
MTU = {Role.BACKBONE: 9192, Role.EDGE: 1500}


def build(topo: Topology) -> dict[str, DeviceConfig]:
    out = {n: DeviceConfig(hostname=n, vendor=d.vendor) for n, d in topo.devices.items()}
    for link in topo.links:
        ends = [link.a.split(":"), link.b.split(":")]
        for (dev, port), peer, addr in zip(ends, ends[::-1], link.subnet):
            out[dev].interfaces.append(Interface(
                name=port,
                ip=f"{addr}/{link.subnet.prefixlen}",
                peer=" ".join(peer),
                isis_metric=link.metric,
                mtu=MTU[link.role],
            ))
    return out


def render(devices: dict[str, DeviceConfig], outdir: Path = Path("out")) -> None:
    """Write the device data (.yml) and the vendor config (.cfg) for each device."""
    env = Environment(
        loader=FileSystemLoader(Path(__file__).parent / "templates"),
        trim_blocks=True, lstrip_blocks=True, undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    outdir.mkdir(exist_ok=True)
    for name, cfg in devices.items():
        data = cfg.model_dump(mode="json")
        (outdir / f"{name}.yml").write_text(yaml.safe_dump(data, sort_keys=False))
        text = env.get_template(f"{data['vendor']}.j2").render(data)
        (outdir / f"{name}.cfg").write_text(text)
        print(f"wrote {outdir}/{name}.yml and {outdir}/{name}.cfg")


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "topology.yml"
    with open(path) as f:
        raw = yaml.safe_load(f)
    try:
        topo = Topology.model_validate(raw)
    except ValidationError as e:
        sys.exit(str(e))
    render(build(topo))
