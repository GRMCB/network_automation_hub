import subprocess

import pytest

from confgen import diff
from confgen.cli import main
from confgen.generate import publish
from confgen.sources import IPAM, KVStore


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


@pytest.fixture
def gitrepo(repo):
    """The scratch repo as a git repository with one commit."""
    git(repo.path, "init", "-q", "-b", "main")
    git(repo.path, "add", ".")
    git(repo.path, "commit", "-q", "-m", "base")
    return repo


def sources(repo):
    return IPAM(repo.path / "sim/ipam.yml"), KVStore(repo.path / "sim/kv.yml")


def run(repo, *args, capsys):
    code = main(["--sot", str(repo.path / "sot"), "--ipam", str(repo.path / "sim/ipam.yml"),
                 "--kv", str(repo.path / "sim/kv.yml"), "diff", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def change_metric(repo, value=1200):
    """Raise the metric of WAN link A1 (dc1-bb1 et-0/0/4 to dc2-bb1 et-0/0/5)."""
    repo.edit("sot/links.yml", lambda links: next(l for l in links if l["id"] == "A1").update(isis_metric=value))


def test_no_changes(gitrepo, capsys):
    code, out, _ = run(gitrepo, "--base", "main", capsys=capsys)
    assert code == 0 and "No config changes." in out


def test_working_tree_change_shows_on_both_ends_of_the_link(gitrepo, capsys):
    change_metric(gitrepo)
    code, out, _ = run(gitrepo, "--base", "main", capsys=capsys)
    assert code == 0 and "2 of 30 devices differ" in out
    assert "-set protocols isis interface et-0/0/4.0 level 2 metric 1000\n" \
           "+set protocols isis interface et-0/0/4.0 level 2 metric 1200" in out     # dc1-bb1
    assert "+set protocols isis interface et-0/0/5.0 level 2 metric 1200" in out     # dc2-bb1
    assert "== dc1-br1" not in out


def test_ref_to_ref(gitrepo):
    change_metric(gitrepo)
    git(gitrepo.path, "commit", "-qam", "metric")
    ipam, kv = sources(gitrepo)
    base = diff.from_ref("main~1", gitrepo.path / "sot", ipam, kv)
    head = diff.from_ref("main", gitrepo.path / "sot", ipam, kv)
    changed = {d.name for d in diff.compare(base, head) if d.status == "changed"}
    assert changed == {"dc1-bb1", "dc2-bb1"}


def test_both_sides_use_the_same_kv_data(gitrepo, capsys):
    """A KV edit is not part of the SoT change, so it must not show up in the diff."""
    gitrepo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))
    code, out, _ = run(gitrepo, "--base", "main", capsys=capsys)
    assert code == 0 and "No config changes." in out


def test_added_and_removed_devices(gitrepo):
    gitrepo.edit("sot/devices.yml", lambda d: d.update({"dc1-bb3": {"role": "bb", "site": "dc1"}}))
    gitrepo.edit("sim/ipam.yml", lambda d: d["loopbacks"].update({"dc1-bb3": "10.255.1.3/32"}))
    ipam, kv = sources(gitrepo)
    base = diff.from_ref("main", gitrepo.path / "sot", ipam, kv)
    head = diff.from_worktree(gitrepo.path / "sot", ipam, kv)
    assert {d.name: d.status for d in diff.compare(base, head)}["dc1-bb3"] == "added"
    assert {d.name: d.status for d in diff.compare(head, base)}["dc1-bb3"] == "removed"


def test_head_that_does_not_build(gitrepo, capsys):
    gitrepo.edit("sot/links.yml", lambda links: links[0]["a"].update(device="dc9-bb1"))
    code, out, _ = run(gitrepo, "--base", "main", capsys=capsys)
    assert code == 1 and "working tree does not build: link A1: unknown device 'dc9-bb1'" in out


def test_unknown_ref(gitrepo, capsys):
    code, _, err = run(gitrepo, "--base", "nope", capsys=capsys)
    assert code == 2 and "unknown git ref 'nope'" in err


def test_not_a_git_repo(repo, capsys):
    code, _, err = run(repo, "--base", "main", capsys=capsys)
    assert code == 2 and "not in a git repository" in err


def test_build_folders(gitrepo, tmp_path, capsys):
    """How CI compares two sides rendered by different confgen versions."""
    publish(gitrepo.build(), tmp_path / "base", gitrepo.path / "sot", gitrepo.path / "sim/ipam.yml", gitrepo.path / "sim/kv.yml")
    change_metric(gitrepo)
    code, out, _ = run(gitrepo, "--base-dir", str(tmp_path / "base"), "--base-label", "main", capsys=capsys)
    assert code == 0 and "base: main" in out and "2 of 30 devices differ" in out


def test_missing_build_folder(gitrepo, tmp_path, capsys):
    code, out, _ = run(gitrepo, "--base-dir", str(tmp_path / "nothing"), capsys=capsys)
    assert code == 1 and "missing manifest.json" in out


def test_markdown_for_a_pr_comment(gitrepo, capsys):
    change_metric(gitrepo)
    code, out, _ = run(gitrepo, "--base", "main", "--format", "markdown", capsys=capsys)
    assert out.startswith(diff.MARKER)
    assert "| `dc1-bb1` | changed | +1 −1 |" in out and "```diff" in out


def test_markdown_is_truncated_to_fit_a_comment(gitrepo):
    change_metric(gitrepo)
    ipam, kv = sources(gitrepo)
    base = diff.from_ref("main", gitrepo.path / "sot", ipam, kv)
    head = diff.from_worktree(gitrepo.path / "sot", ipam, kv)
    text = diff.format_markdown(base, head, diff.compare(base, head), limit=1000)
    assert len(text) < 1000 and "Truncated" in text and "`dc2-bb1`" in text.split("Not shown:")[1]
