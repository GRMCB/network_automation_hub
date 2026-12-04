import pytest
import yaml

from confgen.generate import render
from workflows import drift
from workflows.deploy import deploy
from workflows.lab import Lab


def quiet(_msg):
    pass


@pytest.fixture
def env(repo, tmp_path):
    lab = Lab(tmp_path / "lab")
    lab.init({n: render(c) for n, c in repo.build().devices.items()})

    def intended():
        return {n: render(c) for n, c in repo.build().devices.items()}
    return repo, lab, intended


def set_state(lab, host, **kw):
    path = lab.root / host / "state.yml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **kw}))


def change_ntp(repo):
    repo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))


def test_nothing_to_deploy(env):
    repo, lab, intended = env
    assert [r.status for r in deploy(lab, intended(), ["dc1-bb1"], lambda h, d: True, quiet)] == ["no-change"]


def test_approved_diff_is_deployed(env):
    repo, lab, intended = env
    change_ntp(repo)
    seen = {}
    results = deploy(lab, intended(), ["dc1-bb1"], lambda h, d: seen.setdefault(h, d) is not None, quiet)
    assert results[0].status == "deployed"
    assert "+set system ntp server 10.99.0.1" in seen["dc1-bb1"]
    assert "ntp server 10.99.0.1" in lab.device("dc1-bb1").get_config()


def test_rejected_diff_pushes_nothing(env):
    repo, lab, intended = env
    before = lab.device("dc1-bb1").get_config()
    change_ntp(repo)
    assert deploy(lab, intended(), ["dc1-bb1"], lambda h, d: False, quiet)[0].status == "rejected"
    assert lab.device("dc1-bb1").get_config() == before


def test_failed_postcheck_rolls_back_and_stops_rollout(env):
    repo, lab, intended = env
    before = lab.device("dc1-bb1").get_config()
    change_ntp(repo)
    set_state(lab, "dc1-bb1", break_on_commit=True)
    results = deploy(lab, intended(), ["dc1-bb1", "pop1-er1"], lambda h, d: True, quiet)
    assert [r.status for r in results] == ["rolled-back"]     # pop1-er1 never started
    assert lab.device("dc1-bb1").get_config() == before
    assert lab.device("dc1-bb1").state()["healthy"]


def test_unhealthy_device_fails_precheck(env):
    repo, lab, intended = env
    change_ntp(repo)
    set_state(lab, "dc1-bb1", healthy=False)
    result = deploy(lab, intended(), ["dc1-bb1"], lambda h, d: pytest.fail("should not ask"), quiet)[0]
    assert result.status == "failed" and "precheck" in result.detail


def test_deploy_carries_other_peoples_undeployed_changes(env):
    """Full intended state: my metric change ships with someone else's pending NTP change."""
    repo, lab, intended = env
    change_ntp(repo)
    repo.edit("sot/links.yml", lambda links: links[0].update(isis_metric=60))
    diffs = {}
    deploy(lab, intended(), ["dc1-bb1"], lambda h, d: diffs.setdefault(h, d) is not None, quiet)
    assert "+set system ntp server 10.99.0.1" in diffs["dc1-bb1"]
    assert "+set protocols isis interface et-0/0/4.0 level 2 metric 60" in diffs["dc1-bb1"]


def test_drift_finds_hand_edits_and_undeployed_changes(env, tmp_path):
    repo, lab, intended = env
    with (lab.root / "pop1-er1" / "running.cfg").open("a") as f:
        f.write("set system ntp server 192.0.2.1\n")
    change_ntp(repo)
    found = drift.detect(lab, intended(), quiet)
    assert len(found) == 30   # every router uses ntp/global
    assert "-set system ntp server 192.0.2.1" in found["pop1-er1"]
    page, mail = drift.report(found, tmp_path / "reports")
    assert "30 device(s) differ" in page.read_text()
    assert "Subject: [drift] 30 device(s)" in mail.read_text()
