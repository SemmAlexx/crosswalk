"""Two original reference applications; real HTTP and independent SQLite files."""

import json
import os
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .common import KINDS, canonical, database, digest, identity, now, text, validate_target


def create_reference(role=None, root=None):
    role = role or os.environ.get("CROSSWALK_ROLE", "source")
    if role not in {"source", "crm"}:
        raise ValueError("Reference role is source or crm.")
    root = Path(root or os.environ.get("CROSSWALK_HOME", ".crosswalk"))
    path = root / (role + ".sqlite")
    with database(path) as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,version INTEGER,payload TEXT,etag TEXT,operation TEXT,updated TEXT,PRIMARY KEY(kind,id));
        CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT,id TEXT,version INTEGER,payload TEXT);
        CREATE TABLE IF NOT EXISTS receipts(operation TEXT PRIMARY KEY,requestHash TEXT,body TEXT);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        """)
        con.execute("INSERT OR IGNORE INTO settings VALUES('instance',?)", (uuid.uuid4().hex,))
    app = FastAPI(title=f"Crosswalk owned {role}")

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = request.url.hostname
        origin = request.headers.get("origin")
        if host not in {"127.0.0.1", "localhost", "testserver"} or origin:
            return JSONResponse(
                {"detail": "Reference API accepts local server clients, without browser origins."},
                status_code=403,
            )
        if request.method in {"POST", "PUT"}:
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "JSON required."}, status_code=415)
            if len(await request.body()) > 16384:
                return JSONResponse({"detail": "Record exceeds 16 KiB."}, status_code=413)
        return await call_next(request)

    @app.get("/health")
    def health():
        with database(path) as con:
            instance = con.execute("SELECT value FROM settings WHERE key='instance'").fetchone()[0]
        return {
            "name": "Crosswalk",
            "role": role,
            "scope": "owned_reference_service",
            "ready": True,
            "instance": instance,
        }

    @app.get("/records")
    def records():
        with database(path) as con:
            values = con.execute("SELECT * FROM records ORDER BY kind,id LIMIT 1000").fetchall()
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in values]

    @app.get("/records/{kind}/{record_id}")
    def record(kind: str, record_id: str):
        with database(path) as con:
            row = con.execute(
                "SELECT * FROM records WHERE kind=? AND id=?", (kind, record_id)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Record not found.")
            body = {**dict(row), "payload": json.loads(row["payload"])}
            return JSONResponse(body, headers={"ETag": row["etag"]})

    @app.get("/changes")
    def changes(after: int = 0, limit: int = 100):
        if role != "source" or after < 0 or not 1 <= limit <= 100:
            raise HTTPException(400, "Source cursor must be nonnegative; page size is 1–100.")
        with database(path) as con:
            high = con.execute("SELECT coalesce(max(seq),0) FROM changes").fetchone()[0]
            rows = con.execute(
                "SELECT * FROM changes WHERE seq>? AND seq<=? ORDER BY seq LIMIT ?",
                (after, high, limit),
            ).fetchall()
            events = [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]
            return {
                "highwater": high,
                "events": events,
                "hasMore": bool(events and events[-1]["seq"] < high),
            }

    @app.put("/source/{kind}/{record_id}")
    async def source_write(kind: str, record_id: str, request: Request):
        if role != "source":
            raise HTTPException(404)
        try:
            identity(record_id)
            body = await request.json()
            if (
                kind not in KINDS
                or not isinstance(body, dict)
                or set(body) != {"payload", "expectedVersion"}
                or not isinstance(body["payload"], dict)
            ):
                raise ValueError("Expected payload and expectedVersion.")
            expected = body["expectedVersion"]
            if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
                raise ValueError("expectedVersion must be a nonnegative integer.")
            if len(canonical(body["payload"])) > 4096:
                raise ValueError("Payload exceeds 4 KiB.")
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        with database(path) as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT version FROM records WHERE kind=? AND id=?", (kind, record_id)
            ).fetchone()
            version = row[0] if row else 0
            if version != expected:
                raise HTTPException(409, "Source changed. Reload its current version.")
            if not row and con.execute("SELECT count(*) FROM records").fetchone()[0] >= 1000:
                raise HTTPException(409, "Reference workspace is limited to 1,000 records.")
            payload = canonical(body["payload"])
            con.execute(
                "INSERT OR REPLACE INTO records VALUES(?,?,?,?,?,?,?)",
                (
                    kind,
                    record_id,
                    version + 1,
                    payload,
                    '"src-' + str(version + 1) + '"',
                    None,
                    now(),
                ),
            )
            con.execute(
                "INSERT INTO changes(kind,id,version,payload) VALUES(?,?,?,?)",
                (kind, record_id, version + 1, payload),
            )
            return {"kind": kind, "id": record_id, "version": version + 1}

    @app.put("/crm/{kind}/{record_id}")
    async def crm_write(kind: str, record_id: str, request: Request):
        if role != "crm":
            raise HTTPException(404)
        try:
            identity(record_id)
            body = await request.json()
            if not isinstance(body, dict) or set(body) != {"operation", "sourceVersion", "payload"}:
                raise ValueError("Unexpected write envelope.")
            identity(body["operation"])
            if (
                isinstance(body["sourceVersion"], bool)
                or not isinstance(body["sourceVersion"], int)
                or body["sourceVersion"] < 1
            ):
                raise ValueError("Invalid source version.")
            validate_target(kind, body["payload"])
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(422, str(exc)) from exc
        with database(path) as con:
            con.execute("BEGIN IMMEDIATE")
            # The configured outage is a real HTTP refusal before any write.
            fault = con.execute("SELECT value FROM settings WHERE key='fault'").fetchone()
            fault = fault[0] if fault else "none"
            if fault == "unavailable":
                raise HTTPException(503, "Owned CRM outage rehearsal: nothing committed.")
            old_receipt = con.execute(
                "SELECT * FROM receipts WHERE operation=?", (body["operation"],)
            ).fetchone()
            request_hash = digest({"kind": kind, "id": record_id, **body})
            if old_receipt:
                if old_receipt["requestHash"] != request_hash:
                    raise HTTPException(409, "Operation key already binds a different request.")
                return JSONResponse(json.loads(old_receipt["body"]))
            row = con.execute(
                "SELECT * FROM records WHERE kind=? AND id=?", (kind, record_id)
            ).fetchone()
            if row:
                if request.headers.get("if-match") != row["etag"]:
                    raise HTTPException(412, "Destination changed; comparison is required.")
                if body["sourceVersion"] <= row["version"]:
                    raise HTTPException(
                        409, "Source version is not newer than destination version."
                    )
            elif request.headers.get("if-none-match") != "*":
                raise HTTPException(412, "Creation needs If-None-Match: *.")
            if (
                kind == "order"
                and not con.execute(
                    "SELECT 1 FROM records WHERE kind='customer' AND id=?",
                    (body["payload"]["customerExternalId"],),
                ).fetchone()
            ):
                raise HTTPException(424, "Customer must be delivered first.")
            etag = '"' + digest({**body, "at": now()}) + '"'
            con.execute(
                "INSERT OR REPLACE INTO records VALUES(?,?,?,?,?,?,?)",
                (
                    kind,
                    record_id,
                    body["sourceVersion"],
                    canonical(body["payload"]),
                    etag,
                    body["operation"],
                    now(),
                ),
            )
            receipt = {
                "operation": body["operation"],
                "kind": kind,
                "id": record_id,
                "sourceVersion": body["sourceVersion"],
                "payloadHash": digest(body["payload"]),
                "etag": etag,
                "committedAt": now(),
            }
            con.execute(
                "INSERT INTO receipts VALUES(?,?,?)",
                (body["operation"], request_hash, canonical(receipt)),
            )
            if fault == "lost_ack":
                con.execute("INSERT OR REPLACE INTO settings VALUES('fault','none')")
            con.commit()
            if fault == "lost_ack":
                return JSONResponse(
                    {"detail": "Rehearsed lost acknowledgement after durable commit."},
                    status_code=504,
                )
            return receipt

    @app.get("/receipts/{operation}")
    def receipt(operation: str):
        with database(path) as con:
            row = con.execute(
                "SELECT body FROM receipts WHERE operation=?", (operation,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "No receipt.")
            return json.loads(row[0])

    @app.post("/rehearsal")
    async def rehearsal(request: Request):
        if role != "crm":
            raise HTTPException(404)
        body = await request.json()
        if body not in [{"fault": x} for x in ["none", "unavailable", "lost_ack"]]:
            raise HTTPException(422, "Fault is none, unavailable or lost_ack.")
        with database(path) as con:
            con.execute("INSERT OR REPLACE INTO settings VALUES('fault',?)", (body["fault"],))
        return body

    @app.post("/edit/{kind}/{record_id}")
    async def crm_edit(kind: str, record_id: str, request: Request):
        if role != "crm":
            raise HTTPException(404)
        body = await request.json()
        try:
            if set(body) != {"etag", "displayValue"}:
                raise ValueError("Expected etag and displayValue.")
            value = text(body["displayValue"], "Local CRM edit", 64)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        with database(path) as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT * FROM records WHERE kind=? AND id=?", (kind, record_id)
            ).fetchone()
            if not row or row["etag"] != body["etag"]:
                raise HTTPException(409, "CRM record changed. Reload first.")
            payload = json.loads(row["payload"])
            payload["displayName" if kind == "customer" else "reference"] = value
            etag = '"' + digest({"payload": payload, "at": now()}) + '"'
            con.execute(
                "UPDATE records SET payload=?,etag=?,operation=NULL,updated=? WHERE kind=? AND id=?",
                (canonical(payload), etag, now(), kind, record_id),
            )
            return {"etag": etag}

    return app
