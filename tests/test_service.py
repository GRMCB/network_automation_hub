import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from confgen.api import create_app
from confgen.config import Config, ConfigError, load
from confgen.generate import publish, read_manifest
from workflows.source import SourceError, from_api

ALL = {f"dc{n}-{r}" for n in range(1, 6) for r in ("bb1", "bb2", "br1", "br2")} | \
      {f"pop{n}-{r}" for n in range(1, 6) for r in ("er1", "er2")}

TOKEN = "s3cret"


@pytest.fixture
def cfg(repo, tmp_path):
    p = repo.path
    return Config(sot=p / "sot", ipam=p / "sim/ipam.yml", kv=p / "sim/kv.yml", out=tmp_path / "out", api_token=TOKEN)


@pytest.fixture
def client(cfg, repo):
    publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)
    c = TestClient(create_app(cfg))
    c.headers["Authorization"] = f"Bearer {TOKEN}"
    return c


# ---------- publishing ----------

def test_publish_writes_configs_models_and_manifest(cfg, repo):
    m = publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)
    assert sorted(p.name for p in cfg.out.iterdir()) == sorted(
        ["manifest.json"] + [f"{d}.{ext}" for d in ALL for ext in ("cfg", "yml")])
    assert read_manifest(cfg.out) == m
    assert m["devices"]["dc1-bb2"]["vendor"] == "junos"


def test_build_id_depends_only_on_inputs(cfg, repo):
    first = publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)["build_id"]
    assert publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)["build_id"] == first
    repo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))
    assert publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)["build_id"] != first


def test_publish_drops_devices_removed_from_the_sot(cfg, repo):
    publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)
    repo.edit("sot/devices.yml", lambda d: d.pop("pop1-er1"))
    repo.edit("sot/links.yml", lambda links: links.__setitem__(slice(None), [
        l for l in links if "pop1-er1" not in (l["a"]["device"], l["b"]["device"])]))
    publish(repo.build(), cfg.out, cfg.sot, cfg.ipam, cfg.kv)
    assert not (cfg.out / "pop1-er1.cfg").exists()


# ---------- config file ----------

def test_config_file_paths_are_relative_to_the_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CONFGEN_API_TOKEN", raising=False)
    f = tmp_path / "etc" / "confgen.toml"
    f.parent.mkdir()
    f.write_text('[paths]\nsot = "../data/sot"\n[api]\nport = 9000\n')
    c = load(f)
    assert c.sot == tmp_path / "etc" / "../data/sot" and c.port == 9000 and c.api_token is None


def test_token_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CONFGEN_API_TOKEN", "from-env")
    f = tmp_path / "confgen.toml"
    f.write_text("[api]\n")
    assert load(f).api_token == "from-env"


def test_unknown_config_key_is_an_error(tmp_path):
    f = tmp_path / "confgen.toml"
    f.write_text('[paths]\nsoot = "x"\n')
    with pytest.raises(ConfigError, match="paths.soot"):
        load(f)


# ---------- API ----------

def test_health_needs_no_token(client):
    del client.headers["Authorization"]
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["build_id"]


def test_other_routes_need_the_token(client):
    del client.headers["Authorization"]
    assert client.get("/devices").status_code == 401
    assert client.get("/devices", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_list_devices(client):
    body = client.get("/devices").json()
    assert set(body["devices"]) == ALL


def test_device_config_matches_out_and_is_pinned(client, cfg):
    r = client.get("/devices/dc1-bb1/config")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.text == (cfg.out / "dc1-bb1.cfg").read_text()
    manifest = read_manifest(cfg.out)
    assert r.headers["X-Build-Id"] == manifest["build_id"]
    assert r.headers["X-Config-Sha256"] == manifest["devices"]["dc1-bb1"]["config_sha256"]
    assert client.get("/devices/dc1-bb1/config", headers={"If-None-Match": r.headers["ETag"]}).status_code == 304


def test_device_model(client):
    body = client.get("/devices/pop1-er2").json()
    assert body["hostname"] == "pop1-er2" and body["loopback"] == "10.255.11.2/32" and body["build_id"]


def test_unknown_device_and_path_tricks_are_404(client):
    assert client.get("/devices/bb9/config").status_code == 404
    assert client.get("/devices/..%2Fmanifest/config").status_code == 404


def test_reads_serve_the_published_build_until_a_new_build(client, repo):
    repo.edit("sim/kv.yml", lambda d: d["ntp/global"].update(servers=["10.99.0.1"]))
    assert "10.99.0.1" not in client.get("/devices/dc1-bb1/config").text
    old = client.get("/build").json()["build_id"]
    new = client.post("/build").json()["build_id"]
    assert new != old and "10.99.0.1" in client.get("/devices/dc1-bb1/config").text


def test_failed_build_reports_errors_and_keeps_the_old_build(client, repo):
    old = client.get("/build").json()["build_id"]
    repo.edit("sim/ipam.yml", lambda d: d["links"].pop("A1"))
    r = client.post("/build")
    assert r.status_code == 422 and "IPAM has no prefix for link 'A1'" in r.json()["errors"]
    assert client.get("/build").json()["build_id"] == old
    assert client.get("/validate").status_code == 422


def test_explain(client):
    body = client.get("/devices/dc1-br1/explain").json()
    assert body["settings"]["platform"] == "mx" and body["sources"]["platform"] == "role:br"


def test_no_build_yet_is_503(cfg):
    c = TestClient(create_app(cfg), headers={"Authorization": f"Bearer {TOKEN}"})
    assert c.get("/devices").status_code == 503
    assert c.get("/health").json()["build_id"] is None


# ---------- a workflow fetching from a real server ----------

@pytest.fixture
def server(client, cfg):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(create_app(cfg), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


def test_workflow_fetches_one_pinned_build_over_http(server, cfg):
    build_id, configs = from_api(server, TOKEN)
    assert build_id == read_manifest(cfg.out)["build_id"]
    assert configs["pop1-er1"] == (cfg.out / "pop1-er1.cfg").read_text()


def test_workflow_rejects_a_wrong_token(server):
    with pytest.raises(SourceError, match="401"):
        from_api(server, "wrong")
