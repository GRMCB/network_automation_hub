import shutil
from pathlib import Path

import pytest
import yaml

from confgen.generate import generate
from confgen.sources import IPAM, KVStore

ROOT = Path(__file__).resolve().parent.parent


class Repo:
    """A scratch copy of sot/ and sim/ that a test can edit."""

    def __init__(self, path: Path):
        self.path = path
        shutil.copytree(ROOT / "sot", path / "sot")
        shutil.copytree(ROOT / "sim", path / "sim")

    def load(self, rel: str):
        return yaml.safe_load((self.path / rel).read_text())

    def save(self, rel: str, data) -> None:
        (self.path / rel).write_text(yaml.safe_dump(data, sort_keys=False))

    def edit(self, rel: str, fn) -> None:
        data = self.load(rel)
        fn(data)
        self.save(rel, data)

    def build(self):
        return generate(self.path / "sot", IPAM(self.path / "sim/ipam.yml"), KVStore(self.path / "sim/kv.yml"))


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)
