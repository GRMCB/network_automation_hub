"""Simulated devices that the workflows reach "over NETCONF".

Each device is a folder under lab/:

    lab/<host>/running.cfg   the device's running config
    lab/<host>/state.yml     health and fault injection, edit it to try failure cases:
        reachable: true          false -> every NETCONF call fails (prechecks stop the workflow)
        healthy: true            false -> prechecks fail
        break_on_commit: false   true  -> the device goes unhealthy after the next commit,
                                          so postchecks fail and the workflow rolls back

Commits behave like Junos/EOS commit-confirmed: the previous config is kept until the commit is
confirmed, and rollback() restores it.
"""
from pathlib import Path

import yaml

from .engine import Transient

DEFAULT_STATE = {"reachable": True, "healthy": True, "break_on_commit": False}


class FakeDevice:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.host = self.folder.name

    # --- state helpers ---
    @property
    def _running(self) -> Path:
        return self.folder / "running.cfg"

    @property
    def _rollback(self) -> Path:
        return self.folder / "rollback.cfg"

    def state(self) -> dict:
        path = self.folder / "state.yml"
        return {**DEFAULT_STATE, **(yaml.safe_load(path.read_text()) if path.exists() else {})}

    def _set_state(self, **changes) -> None:
        (self.folder / "state.yml").write_text(yaml.safe_dump({**self.state(), **changes}, sort_keys=False))

    def _connect(self) -> None:
        if not self.state()["reachable"]:
            raise Transient(f"{self.host}: NETCONF session refused")

    # --- NETCONF-like operations ---
    def get_config(self) -> str:
        self._connect()
        return self._running.read_text() if self._running.exists() else ""

    def health(self) -> dict:
        self._connect()
        return {"healthy": self.state()["healthy"]}

    def commit_confirmed(self, candidate: str) -> None:
        self._connect()
        self._rollback.write_text(self.get_config())
        self._running.write_text(candidate)
        if self.state()["break_on_commit"]:
            self._set_state(healthy=False)

    def confirm(self) -> None:
        self._connect()
        self._rollback.unlink(missing_ok=True)

    def rollback(self) -> None:
        self._connect()
        if self._rollback.exists():
            self._running.write_text(self._rollback.read_text())
            self._rollback.unlink()
        if self.state()["break_on_commit"]:
            self._set_state(healthy=True)


class Lab:
    def __init__(self, root: Path = Path("lab")):
        self.root = Path(root)

    def init(self, configs: dict[str, str]) -> None:
        """Seed every device with a running config, as if just onboarded."""
        for host, text in configs.items():
            folder = self.root / host
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "running.cfg").write_text(text)
            (folder / "state.yml").write_text(yaml.safe_dump(DEFAULT_STATE, sort_keys=False))

    def hosts(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if (p / "running.cfg").exists()) if self.root.exists() else []

    def device(self, host: str) -> FakeDevice:
        if host not in self.hosts():
            raise KeyError(f"{host} is not in {self.root}/ (run: python -m workflows lab-init)")
        return FakeDevice(self.root / host)
