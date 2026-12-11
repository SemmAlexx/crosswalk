"""Loopback operator console. Remote-reference access stays on the server."""

import fcntl
import hmac
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .common import KINDS, identity, implementation_hash
from .pipeline import Pipeline, Problem

ROOT = Path(__file__).resolve().parent.parent


def create_app(home=None, source=None, crm=None, test=False):
    home = Path(home or os.environ.get("CROSSWALK_HOME", ROOT / ".crosswalk"))
    source = source or os.environ.get("CROSSWALK_SOURCE", "http://127.0.0.1:8901")
    crm = crm or os.environ.get("CROSSWALK_CRM", "http://127.0.0.1:8902")
    session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    build_hash = implementation_hash()

    @asynccontextmanager
    async def lifespan(app):
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        owner = (home / "operator.lock").open("a+")
        (home / "operator.lock").chmod(0o600)
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            owner.close()
            raise RuntimeError("Another Crosswalk operator owns this workspace.") from None
        engine = Pipeline(home, source, crm)
        app.state.engine = engine
        try:
            yield
        finally:
            engine.close()
            fcntl.flock(owner, fcntl.LOCK_UN)
            owner.close()

    app = FastAPI(
        title="Crosswalk", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        allowed = {"127.0.0.1", "localhost"} | ({"testserver"} if test else set())
        if request.url.hostname not in allowed:
            return JSONResponse({"detail": "Loopback host required."}, status_code=403)
        origin = request.headers.get("origin")
        expected = request.url.scheme + "://" + request.url.netloc
        if origin and origin != expected:
            return JSONResponse({"detail": "Same-origin requests required."}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if not hmac.compare_digest(
                request.cookies.get("crosswalk_session", ""), session
            ) or not hmac.compare_digest(request.headers.get("x-crosswalk-csrf", ""), csrf):
                return JSONResponse(
                    {"detail": "Reload the workspace to establish a local session."},
                    status_code=403,
                )
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "JSON required."}, status_code=415)
            size = 0
            chunks = []
            async for chunk in request.stream():
                size += len(chunk)
                if size > 16384:
                    return JSONResponse({"detail": "Request exceeds 16 KiB."}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Problem)
    async def problem_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(ValueError)
    async def value_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/health")
    def health():
        return {
            "name": "Crosswalk",
            "version": "1.0.0",
            "ready": True,
            "scope": "owned_local_reference_integration",
            "implementationHash": build_hash,
        }

    @app.get("/api/workspace")
    def workspace():
        response = JSONResponse({**app.state.engine.snapshot(), "csrf": csrf})
        response.set_cookie(
            "crosswalk_session", session, httponly=True, samesite="strict", path="/"
        )
        return response

    @app.get("/api/systems")
    def systems():
        engine = app.state.engine
        results = {}
        for role, url in [("source", engine.source), ("crm", engine.crm)]:
            try:
                response = engine.call("GET", url, "/records")
                if response.status_code != 200:
                    raise Problem("Reference could not be read.", 503)
                rows = engine.body(response)
                if not isinstance(rows, list):
                    raise Problem("Invalid reference record list.", 502)
                results[role] = {"ready": True, "records": rows}
            except Problem as exc:
                results[role] = {"ready": False, "records": [], "error": str(exc)}
        return results

    async def body(request, keys):
        try:
            result = await request.json()
        except ValueError as exc:
            raise HTTPException(422, "Valid JSON required.") from exc
        if not isinstance(result, dict) or set(result) != set(keys):
            raise HTTPException(422, "Unexpected request fields.")
        return result

    @app.post("/api/pull")
    async def pull(request: Request):
        await body(request, [])
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(app.state.engine.pull)

    @app.post("/api/deliver")
    async def deliver(request: Request):
        await body(request, [])
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(app.state.engine.deliver)

    @app.get("/api/operations/{seq}/compare")
    def compare(seq: int):
        return app.state.engine.compare(seq)

    @app.post("/api/operations/{seq}/reconcile")
    async def reconcile(seq: int, request: Request):
        data = await body(request, ["revision", "planHash"])
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(
            app.state.engine.reconcile, seq, data["revision"], data["planHash"]
        )

    @app.post("/api/operations/{seq}/rebase")
    async def rebase(seq: int, request: Request):
        data = await body(request, ["revision", "planHash", "comparisonHash", "note"])
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(
            app.state.engine.rebase,
            seq,
            data["revision"],
            data["planHash"],
            data["comparisonHash"],
            data["note"],
        )

    @app.post("/api/source/{kind}/{record_id}")
    async def source_write(kind: str, record_id: str, request: Request):
        identity(record_id)
        if kind not in KINDS:
            raise HTTPException(422, "Unknown record kind.")
        data = await body(request, ["expectedVersion", "payload"])
        response = app.state.engine.call(
            "PUT", app.state.engine.source, f"/source/{kind}/{record_id}", json=data
        )
        return JSONResponse(app.state.engine.body(response), status_code=response.status_code)

    @app.post("/api/crm/{kind}/{record_id}/edit")
    async def crm_edit(kind: str, record_id: str, request: Request):
        identity(record_id)
        if kind not in KINDS:
            raise HTTPException(422, "Unknown record kind.")
        data = await body(request, ["etag", "displayValue"])
        response = app.state.engine.call(
            "POST", app.state.engine.crm, f"/edit/{kind}/{record_id}", json=data
        )
        return JSONResponse(app.state.engine.body(response), status_code=response.status_code)

    @app.post("/api/rehearsal")
    async def rehearsal(request: Request):
        data = await body(request, ["fault"])
        response = app.state.engine.call("POST", app.state.engine.crm, "/rehearsal", json=data)
        if response.status_code == 200:
            from .common import database

            with database(app.state.engine.path) as con:
                app.state.engine.log(
                    con,
                    0,
                    "rehearsal_configured",
                    "Owned CRM test condition: " + str(data["fault"]),
                )
        return JSONResponse(app.state.engine.body(response), status_code=response.status_code)

    @app.get("/api/export.{format}")
    def export(format: str):
        if format not in {"json", "csv"}:
            raise HTTPException(404)
        return Response(
            app.state.engine.export(format),
            media_type="application/json" if format == "json" else "text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="crosswalk-observed-reconciliation.'
                + format
                + '"'
            },
        )

    dist = ROOT / "frontend/dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="operator")
    return app
