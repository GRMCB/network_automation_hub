"""Show what a SoT change does to the generated configs.

Each side of the comparison is one of:
  a git ref       the SoT folder as it was at that commit, rendered with this code
  the work tree   the SoT folder as it is on disk now (the default head)
  a build folder  configs already rendered, e.g. by another confgen version (`confgen build --out`)

Both sides of a ref or work-tree comparison use the same code and the same IPAM and KV data,
loaded once, so the diff shows only what the SoT change does, not a KV edit or template change
made in the meantime.
"""
import difflib
import io
import json
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from .errors import describe
from .generate import BuildError, generate, render
from .loader import LoadError
from .sources import IPAM, KVStore

MARKER = "<!-- confgen-diff -->"     # lets CI find and update its own PR comment
COMMENT_LIMIT = 60_000               # GitHub rejects comments over 65,536 characters


class GitError(Exception):
    pass


@dataclass
class Side:
    label: str
    configs: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class DeviceDiff:
    name: str
    status: str          # added | removed | changed | unchanged
    diff: str = ""

    @property
    def counts(self) -> tuple[int, int]:
        lines = self.diff.splitlines()
        plus = sum(1 for l in lines if l.startswith("+") and not l.startswith("+++"))
        minus = sum(1 for l in lines if l.startswith("-") and not l.startswith("---"))
        return plus, minus


# ---------- building each side ----------

def _git(repo: Path, *args: str, binary: bool = False):
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=not binary)
    if run.returncode:
        err = run.stderr if not binary else run.stderr.decode(errors="replace")
        raise GitError(f"git {' '.join(args)}: {err.strip()}")
    return run.stdout


def _render(sot_dir: Path, label: str, ipam: IPAM, kv: KVStore) -> Side:
    side = Side(label)
    try:
        build = generate(sot_dir, ipam, kv)
    except (BuildError, LoadError, ValidationError) as e:
        side.errors = describe(e)
    else:
        side.configs = {name: render(cfg) for name, cfg in build.devices.items()}
        side.warnings = build.warnings
    return side


@contextmanager
def sot_at(ref: str, sot_dir: Path):
    """Yield a temporary folder holding the SoT folder as it was at a git ref."""
    sot_dir = Path(sot_dir).resolve()
    root = Path(_git(sot_dir, "rev-parse", "--show-toplevel").strip()).resolve()
    rel = sot_dir.relative_to(root).as_posix()
    _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    data = _git(root, "archive", "--format=tar", ref, "--", rel, binary=True)
    with tempfile.TemporaryDirectory(prefix="confgen-diff-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(tmp, filter="data")
        yield Path(tmp) / rel


def from_ref(ref: str, sot_dir: Path, ipam: IPAM, kv: KVStore, label: str | None = None) -> Side:
    try:
        short = _git(Path(sot_dir).resolve(), "rev-parse", "--short", "--verify", f"{ref}^{{commit}}").strip()
    except GitError as e:
        if "not a git repository" in str(e):
            raise GitError(f"{sot_dir} is not in a git repository, so it has no refs to compare") from None
        raise GitError(f"unknown git ref '{ref}' (for a PR base, fetch it first: git fetch origin main)") from None
    label = label or (ref if ref.startswith(short) else f"{ref} ({short})")
    with sot_at(ref, sot_dir) as tree:
        return _render(tree, label, ipam, kv)


def from_worktree(sot_dir: Path, ipam: IPAM, kv: KVStore, label: str | None = None) -> Side:
    return _render(Path(sot_dir), label or "working tree", ipam, kv)


def from_dir(out_dir: Path, label: str | None = None) -> Side:
    out_dir = Path(out_dir)
    manifest = out_dir / "manifest.json"
    if not manifest.is_file():
        return Side(label or str(out_dir), errors=[f"no build in {out_dir} (missing manifest.json): it failed or never ran"])
    m = json.loads(manifest.read_text())
    commit = (m.get("sot_commit") or "")[:12]
    label = label or f"{out_dir} (build {m['build_id']}" + (f", sot {commit})" if commit else ")")
    configs = {name: (out_dir / f"{name}.cfg").read_text() for name in m["devices"]}
    return Side(label, configs, warnings=m.get("warnings", []))


# ---------- comparing ----------

def compare(base: Side, head: Side) -> list[DeviceDiff]:
    out = []
    for name in sorted(set(base.configs) | set(head.configs)):
        old, new = base.configs.get(name), head.configs.get(name)
        status = "added" if old is None else "removed" if new is None else "changed" if old != new else "unchanged"
        diff = "".join(difflib.unified_diff(
            (old or "").splitlines(keepends=True), (new or "").splitlines(keepends=True),
            fromfile=f"{name} ({base.label})", tofile=f"{name} ({head.label})",
        ))
        out.append(DeviceDiff(name, status, diff))
    return out


def _summary(diffs: list[DeviceDiff]) -> str:
    changed = [d for d in diffs if d.status != "unchanged"]
    if not changed:
        return "No config changes."
    parts = [f"{sum(d.status == s for d in diffs)} {s}" for s in ("changed", "added", "removed") if any(d.status == s for d in diffs)]
    return f"{len(changed)} of {len(diffs)} devices differ: {', '.join(parts)}."


def format_text(base: Side, head: Side, diffs: list[DeviceDiff]) -> str:
    lines = [f"base: {base.label}", f"head: {head.label}"]
    for side in (base, head):
        lines += [f"error: {side.label} does not build: {e}" for e in side.errors]
    if base.ok and head.ok:
        lines.append(_summary(diffs))
        for w in head.warnings:
            lines.append(f"warning: {w}")
        for d in diffs:
            if d.status != "unchanged":
                plus, minus = d.counts
                lines += ["", f"== {d.name}: {d.status} (+{plus} -{minus})", d.diff.rstrip("\n")]
    return "\n".join(lines) + "\n"


def format_markdown(base: Side, head: Side, diffs: list[DeviceDiff], limit: int = COMMENT_LIMIT) -> str:
    head_lines = [MARKER, "## Generated config diff", "", f"**Base:** `{base.label}`  ", f"**Head:** `{head.label}`", ""]
    for side, name in ((base, "base"), (head, "head")):
        if side.errors:
            head_lines += [f"### :x: The {name} does not build", "", "```", *side.errors, "```", ""]
    if not (base.ok and head.ok):
        return "\n".join(head_lines) + "\n"

    head_lines.append(f"**{_summary(diffs)}**")
    if head.warnings:
        head_lines += ["", ":warning: Warnings:", *[f"- {w}" for w in head.warnings]]
    rows = [d for d in diffs if d.status != "unchanged"]
    if rows:
        head_lines += ["", "| Device | Change | Lines |", "|---|---|---|"]
        head_lines += [f"| `{d.name}` | {d.status} | +{d.counts[0]} −{d.counts[1]} |" for d in rows]
    text = "\n".join(head_lines) + "\n"

    for i, d in enumerate(rows):
        block = f"\n<details><summary><code>{d.name}</code>: {d.status}</summary>\n\n```diff\n{d.diff.rstrip()}\n```\n</details>\n"
        if len(text) + len(block) > limit - 300:
            rest = ", ".join(f"`{r.name}`" for r in rows[i:])
            text += f"\n:scissors: Truncated to fit a PR comment. Not shown: {rest}. The full diff is in the job summary.\n"
            break
        text += block
    return text
