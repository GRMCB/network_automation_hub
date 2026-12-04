"""Deployment workflow: precheck, diff approval, push, postcheck, rollback.

It deploys the full intended state rendered from the SoT, not individual changes. So the diff a
user approves contains every undeployed SoT change for that device, including other people's
(for example, an NTP change in the KV store). Devices go one at a time, and the rollout stops at
the first failure to limit the blast radius.
"""
import difflib
from dataclasses import dataclass
from typing import Callable

from .engine import ActivityFailed, Workflow
from .lab import FakeDevice, Lab

Approver = Callable[[str, str], bool]      # (host, diff) -> approved?


def unified_diff(running: str, intended: str, host: str) -> str:
    return "".join(difflib.unified_diff(
        running.splitlines(keepends=True), intended.splitlines(keepends=True),
        fromfile=f"{host} (running)", tofile=f"{host} (intended)",
    ))


def precheck(dev: FakeDevice) -> None:
    if not dev.health()["healthy"]:
        raise RuntimeError(f"{dev.host} is unhealthy before the change")


def postcheck(dev: FakeDevice, intended: str) -> None:
    if not dev.health()["healthy"]:
        raise RuntimeError(f"{dev.host} is unhealthy after the change")
    if dev.get_config() != intended:
        raise RuntimeError(f"{dev.host} running config does not match the intended config")


@dataclass
class Result:
    host: str
    status: str            # deployed | no-change | rejected | failed | rolled-back
    detail: str = ""


def deploy_device(dev: FakeDevice, intended: str, approve: Approver, log=print) -> Result:
    wf = Workflow(f"deploy:{dev.host}", log=log)
    try:
        wf.activity("precheck", precheck, dev)
        diff = wf.activity("diff", lambda: unified_diff(dev.get_config(), intended, dev.host))
    except ActivityFailed as e:
        return Result(dev.host, "failed", str(e))
    if not diff:
        log(f"[{wf.name}] no changes")
        return Result(dev.host, "no-change")
    if not approve(dev.host, diff):
        log(f"[{wf.name}] diff rejected; nothing pushed")
        return Result(dev.host, "rejected")
    try:
        wf.activity("push", dev.commit_confirmed, intended)
        wf.activity("postcheck", postcheck, dev, intended, retries=0)
        wf.activity("confirm", dev.confirm)
    except ActivityFailed as e:
        try:
            wf.activity("rollback", dev.rollback)
        except ActivityFailed:
            # On a real device the unconfirmed commit reverts itself when its timer expires.
            log(f"[{wf.name}] ALERT: rollback failed; relying on commit-confirmed to revert")
            return Result(dev.host, "failed", str(e))
        log(f"[{wf.name}] ALERT: rolled back, operator attention needed")
        return Result(dev.host, "rolled-back", str(e))
    return Result(dev.host, "deployed")


def deploy(lab: Lab, intended: dict[str, str], hosts: list[str], approve: Approver, log=print) -> list[Result]:
    results = []
    for host in hosts:
        result = deploy_device(lab.device(host), intended[host], approve, log)
        results.append(result)
        if result.status in ("failed", "rolled-back"):
            skipped = hosts[len(results):]
            if skipped:
                log(f"stopping rollout; not started: {', '.join(skipped)}")
            break
    return results
