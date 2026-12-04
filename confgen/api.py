"""HTTP API for Config Gen. Start it with `confgen serve`.

Reads serve the last published build in the out folder, so every client (a workflow, drift
detection, a UI) sees the same pinned artifact until someone runs a new build. Each config
response carries the build id and the config's sha256, which a workflow can record and check.

    GET  /health                       liveness, and the current build id
    GET  /build                        the current build's manifest
    POST /build                        render from the SoT and publish a new build
    GET  /validate                     run every check without publishing
    GET  /devices                      devices in the current build
    GET  /devices/{name}               the device model (out/<name>.yml) as JSON
    GET  /devices/{name}/config        the rendered config (out/<name>.cfg) as text
    GET  /devices/{name}/explain       each resolved setting and the layer that set it

Interactive docs are at /docs. If an API token is configured, every route except /health needs
`Authorization: Bearer <token>`.
"""
import hashlib
import hmac
import threading

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import ValidationError

from . import __version__
from .config import Config
from .errors import describe
from .generate import BuildError, generate, prepare, publish, read_manifest
from .loader import LoadError
from .sources import IPAM, KVStore


def create_app(cfg: Config) -> FastAPI:
    # FastAPI's built-in OpenTelemetry is off: unused here, and fastapi 0.165 crashes on every
    # request with opentelemetry-api 1.46+ (get_logger's arguments became keyword-only).
    app = FastAPI(title="confgen", version=__version__, description=__doc__,
                  telemetry={"tracing": False, "metrics": False, "logs": False})
    build_lock = threading.Lock()

    def authorize(authorization: str | None = Header(default=None)) -> None:
        if cfg.api_token and not hmac.compare_digest(authorization or "", f"Bearer {cfg.api_token}"):
            raise HTTPException(401, "missing or wrong bearer token", headers={"WWW-Authenticate": "Bearer"})

    def manifest() -> dict:
        m = read_manifest(cfg.out)
        if m is None:
            raise HTTPException(503, "no build published yet: POST /build or run `confgen build`")
        return m

    def device(name: str) -> tuple[dict, dict]:
        m = manifest()
        if name not in m["devices"]:    # also stops path tricks: only names from the manifest are read
            raise HTTPException(404, f"device '{name}' is not in build {m['build_id']}")
        return m, m["devices"][name]

    def read_file(name: str, suffix: str) -> tuple[dict, dict, str]:
        """Read one device file from the current build. A build swapping out/ mid-read is retried,
        and a config is only returned if its hash matches the manifest it was served with."""
        for _ in range(3):
            m, info = device(name)
            try:
                text = (cfg.out / f"{name}{suffix}").read_text()
            except FileNotFoundError:
                continue
            if suffix == ".cfg" and hashlib.sha256(text.encode()).hexdigest() != info["config_sha256"]:
                continue
            return m, info, text
        raise HTTPException(503, "build changed while reading; retry")

    def sources() -> tuple[IPAM, KVStore]:
        return IPAM(cfg.ipam), KVStore(cfg.kv)

    @app.exception_handler(BuildError)
    def _build_error(_: Request, e: BuildError):
        return JSONResponse(status_code=422, content={"ok": False, "errors": e.errors})

    @app.exception_handler(LoadError)
    def _load_error(_: Request, e: LoadError):
        return JSONResponse(status_code=422, content={"ok": False, "errors": [str(e)]})

    @app.exception_handler(ValidationError)
    def _validation_error(_: Request, e: ValidationError):
        return JSONResponse(status_code=422, content={"ok": False, "errors": describe(e)})

    @app.get("/health")
    def health():
        m = read_manifest(cfg.out)
        return {"status": "ok", "version": __version__, "build_id": m and m["build_id"]}

    secured = [Depends(authorize)]

    @app.get("/build", dependencies=secured)
    def get_build():
        return manifest()

    @app.post("/build", dependencies=secured)
    def post_build():
        if not build_lock.acquire(blocking=False):
            raise HTTPException(409, "a build is already running")
        try:
            build = generate(cfg.sot, *sources())
            return publish(build, cfg.out, cfg.sot, cfg.ipam, cfg.kv)
        finally:
            build_lock.release()

    @app.get("/validate", dependencies=secured)
    def validate():
        build = prepare(cfg.sot, *sources())
        return {"ok": True, "devices": len(build.inventory.devices), "links": len(build.inventory.links),
                "warnings": build.warnings}

    @app.get("/devices", dependencies=secured)
    def devices():
        m = manifest()
        return {"build_id": m["build_id"], "devices": m["devices"]}

    @app.get("/devices/{name}", dependencies=secured)
    def device_model(name: str):
        m, _, text = read_file(name, ".yml")
        return {"build_id": m["build_id"], **yaml.safe_load(text)}

    @app.get("/devices/{name}/config", dependencies=secured, response_class=PlainTextResponse)
    def device_config(name: str, if_none_match: str | None = Header(default=None)):
        m, info, text = read_file(name, ".cfg")
        etag = f'"{info["config_sha256"]}"'
        headers = {"ETag": etag, "X-Build-Id": m["build_id"], "X-Config-Sha256": info["config_sha256"]}
        if if_none_match == etag:
            return PlainTextResponse(status_code=304, headers=headers)
        return PlainTextResponse(text, headers=headers)

    @app.get("/devices/{name}/explain", dependencies=secured)
    def explain(name: str):
        build = prepare(cfg.sot, *sources())
        if name not in build.resolved:
            raise HTTPException(404, f"device '{name}' is not in the SoT")
        res = build.resolved[name]
        return {"device": name, "settings": res.settings.model_dump(), "sources": res.sources}

    return app
