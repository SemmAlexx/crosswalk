"""Durable, bounded, explicitly operated synchronization over real REST calls."""

import csv
import io
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .common import KINDS, canonical, database, digest, identity, mapped, now


class Problem(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def endpoint(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
        or parsed.path not in {"", "/"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Reference endpoints must be distinct HTTP loopback ports without credentials or paths."
        )
    return value.rstrip("/")


class Pipeline:
    def __init__(self, root, source, crm, client=None):
        self.root = Path(root)
        self.path = self.root / "bridge.sqlite"
        self.source = endpoint(source)
        self.crm = endpoint(crm)
        if self.source == self.crm:
            raise ValueError("The source and CRM must be separate services.")
        self.client = client or httpx.Client(timeout=3, trust_env=False, follow_redirects=False)
        self.mutex = threading.Lock()
        with database(self.path) as con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS ops(seq INTEGER PRIMARY KEY,kind TEXT,recordId TEXT,sourceVersion INTEGER,source TEXT,payload TEXT,state TEXT,reason TEXT,attempts INTEGER,revision INTEGER,baseEtag TEXT,requestBody TEXT,receipt TEXT,updated TEXT);
            CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY AUTOINCREMENT,seq INTEGER,event TEXT,detail TEXT,at TEXT);
            INSERT OR IGNORE INTO meta VALUES('cursor','0');
            INSERT OR IGNORE INTO meta VALUES('highwater','0');
            """)
            interrupted = con.execute("SELECT seq FROM ops WHERE state='inflight'").fetchall()
            con.execute(
                "UPDATE ops SET state='uncertain',reason='Operator process stopped during a request. Reconcile its receipt before another write.',revision=revision+1,updated=? WHERE state='inflight'",
                (now(),),
            )
            for row in interrupted:
                self.log(con, row[0], "interrupted", "No automatic replay on startup.")

    def close(self):
        self.client.close()

    @staticmethod
    def log(con, seq, event, detail):
        con.execute(
            "INSERT INTO journal(seq,event,detail,at) VALUES(?,?,?,?)", (seq, event, detail, now())
        )

    def call(self, method, base, path, **kwargs):
        try:
            response = self.client.request(method, base + path, **kwargs)
        except httpx.HTTPError as exc:
            raise Problem(
                "Reference service is unreachable or its response timed out.", 503
            ) from exc
        if len(response.content) > 2_000_000:
            raise Problem("Reference response exceeds the 2 MB contract.", 502)
        return response

    @staticmethod
    def body(response):
        try:
            return response.json()
        except ValueError as exc:
            raise Problem("Reference service returned invalid JSON.", 502) from exc

    def pin(self):
        for role, url in [("source", self.source), ("crm", self.crm)]:
            response = self.call("GET", url, "/health")
            body = self.body(response)
            if (
                response.status_code != 200
                or not isinstance(body, dict)
                or body.get("role") != role
                or not body.get("ready")
                or not isinstance(body.get("instance"), str)
            ):
                raise Problem("Expected a ready owned " + role + " service.", 503)
            identity(body["instance"])
            key = role + "Instance"
            value = canonical({"instance": body["instance"], "url": url})
            with database(self.path) as con:
                existing = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
                if existing and existing[0] != value:
                    raise Problem(
                        "Reference identity changed. Use a fresh owned bridge workspace; existing receipts are not transferable."
                    )
                con.execute("INSERT OR IGNORE INTO meta VALUES(?,?)", (key, value))

    def locked(self, action):
        if not self.mutex.acquire(blocking=False):
            raise Problem("Another sync action is running. Wait for its result.")
        try:
            self.pin()
            return action()
        finally:
            self.mutex.release()

    def snapshot(self):
        with database(self.path) as con:
            meta = dict(con.execute("SELECT key,value FROM meta"))
            ops = []
            for row in con.execute("SELECT * FROM ops ORDER BY seq DESC LIMIT 1000"):
                item = dict(row)
                for name in ["source", "payload", "requestBody", "receipt"]:
                    item[name] = json.loads(item[name]) if item[name] else None
                item["planHash"] = digest(
                    {
                        k: item[k]
                        for k in [
                            "seq",
                            "revision",
                            "state",
                            "baseEtag",
                            "payload",
                            "sourceVersion",
                        ]
                    }
                )
                ops.append(item)
            return {
                "cursor": int(meta["cursor"]),
                "highwater": int(meta["highwater"]),
                "operations": ops,
                "totalOperations": con.execute("SELECT count(*) FROM ops").fetchone()[0],
                "journal": [
                    dict(r) for r in con.execute("SELECT * FROM journal ORDER BY id DESC LIMIT 400")
                ],
                "contract": "crosswalk-reference-v1",
                "updatedAt": now(),
                "localOnly": True,
            }

    def pull(self):
        def action():
            with database(self.path) as con:
                cursor = int(con.execute("SELECT value FROM meta WHERE key='cursor'").fetchone()[0])
                total = con.execute("SELECT count(*) FROM ops").fetchone()[0]
            response = self.call("GET", self.source, f"/changes?after={cursor}&limit=100")
            if response.status_code != 200:
                raise Problem("Source changes could not be read.", 503)
            page = self.body(response)
            if (
                not isinstance(page, dict)
                or set(page) != {"highwater", "events", "hasMore"}
                or type(page["highwater"]) is not int
                or page["highwater"] < cursor
                or type(page["hasMore"]) is not bool
                or not isinstance(page["events"], list)
                or len(page["events"]) > 100
            ):
                raise Problem("Source cursor contract is invalid.", 502)
            rows = []
            previous = cursor
            for event in page["events"]:
                if (
                    not isinstance(event, dict)
                    or set(event) != {"seq", "kind", "id", "version", "payload"}
                    or type(event["seq"]) is not int
                    or event["seq"] != previous + 1
                    or event["seq"] > page["highwater"]
                    or event["kind"] not in KINDS
                    or type(event["version"]) is not int
                    or event["version"] < 1
                ):
                    raise Problem(
                        "Source event order or shape is invalid. Cursor was not advanced.", 502
                    )
                identity(event["id"])
                previous = event["seq"]
                try:
                    payload = mapped(event["kind"], event["payload"])
                    state, reason = "pending", "Ready for one-way delivery."
                except ValueError as exc:
                    payload, state, reason = None, "invalid", str(exc)
                rows.append((event, payload, state, reason))
            if (previous < page["highwater"]) != page["hasMore"] or (
                not rows and page["highwater"] != cursor
            ):
                raise Problem("Source page is incomplete or inconsistent.", 502)
            if total + len(rows) > 1000:
                raise Problem(
                    "This local release is limited to 1,000 captured source events. No page was committed."
                )
            with database(self.path) as con:
                con.execute("BEGIN IMMEDIATE")
                for event, payload, state, reason in rows:
                    last = con.execute(
                        "SELECT sourceVersion FROM ops WHERE kind=? AND recordId=? ORDER BY seq DESC LIMIT 1",
                        (event["kind"], event["id"]),
                    ).fetchone()
                    if event["version"] != (last[0] + 1 if last else 1):
                        raise Problem(
                            "Source version history is not contiguous. No page was committed.", 502
                        )
                    con.execute(
                        "UPDATE ops SET state='superseded',reason='A newer source version was captured.',revision=revision+1,updated=? WHERE kind=? AND recordId=? AND state IN ('pending','retry','invalid','conflict')",
                        (now(), event["kind"], event["id"]),
                    )
                    con.execute(
                        "INSERT INTO ops VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            event["seq"],
                            event["kind"],
                            event["id"],
                            event["version"],
                            canonical(event["payload"]),
                            canonical(payload) if payload else None,
                            state,
                            reason,
                            0,
                            1,
                            None,
                            None,
                            None,
                            now(),
                        ),
                    )
                    self.log(con, event["seq"], "captured", reason)
                con.execute("UPDATE meta SET value=? WHERE key='cursor'", (str(previous),))
                con.execute(
                    "UPDATE meta SET value=? WHERE key='highwater'", (str(page["highwater"]),)
                )
            return {"captured": len(rows), "cursor": previous, "hasMore": page["hasMore"]}

        return self.locked(action)

    def set_state(self, seq, state, reason, receipt=None):
        with database(self.path) as con:
            con.execute(
                "UPDATE ops SET state=?,reason=?,receipt=coalesce(?,receipt),revision=revision+1,updated=? WHERE seq=?",
                (state, reason, canonical(receipt) if receipt else None, now(), seq),
            )
            self.log(con, seq, state, reason)

    def verify_receipt(self, row, body):
        expected = {
            "operation": row["requestBody"]["operation"],
            "kind": row["kind"],
            "id": row["recordId"],
            "sourceVersion": row["sourceVersion"],
            "payloadHash": digest(row["payload"]),
        }
        if (
            not isinstance(body, dict)
            or any(body.get(k) != v for k, v in expected.items())
            or not isinstance(body.get("etag"), str)
            or not body["etag"].startswith('"')
            or not isinstance(body.get("committedAt"), str)
        ):
            raise Problem("CRM receipt does not match the exact planned request.", 502)
        return body

    def _deliver(self, seq):
        ops = self.snapshot()["operations"]
        row = next((o for o in ops if o["seq"] == seq), None)
        if not row or row["state"] not in {"pending", "retry"}:
            return False
        # Never bypass an unresolved earlier request for the same identity.
        if any(
            o["kind"] == row["kind"]
            and o["recordId"] == row["recordId"]
            and o["seq"] < seq
            and o["state"] in {"uncertain", "inflight"}
            for o in ops
        ):
            return False
        if row["kind"] == "order":
            parent = row["payload"]["customerExternalId"]
            parent_response = self.call("GET", self.crm, "/records/customer/" + parent)
            if parent_response.status_code != 200:
                self.set_state(
                    seq, "retry", "Customer must be delivered first; no order write attempted."
                )
                return False
        if not row["requestBody"]:
            response = self.call("GET", self.crm, f"/records/{row['kind']}/{row['recordId']}")
            if response.status_code not in {200, 404}:
                raise Problem("Destination cannot be inspected before writing.", 503)
            target = self.body(response) if response.status_code == 200 else None
            sent = [
                o
                for o in ops
                if o["kind"] == row["kind"]
                and o["recordId"] == row["recordId"]
                and o["seq"] < seq
                and o["state"] == "delivered"
            ]
            previous = max(sent, key=lambda o: o["seq"]) if sent else None
            expected_etag = previous["receipt"]["etag"] if previous else None
            if target and (not previous or target.get("etag") != expected_etag):
                self.set_state(
                    seq,
                    "conflict",
                    "CRM has a pre-existing or independently edited value. Compare before replacement.",
                )
                return False
            if previous and not target:
                self.set_state(
                    seq,
                    "conflict",
                    "Previously delivered destination record is missing. Compare before recreation.",
                )
                return False
            body = {
                "operation": "cw_"
                + digest(
                    {
                        "seq": seq,
                        "revision": row["revision"],
                        "kind": row["kind"],
                        "id": row["recordId"],
                        "payload": row["payload"],
                    }
                )[:40],
                "sourceVersion": row["sourceVersion"],
                "payload": row["payload"],
            }
            with database(self.path) as con:
                con.execute(
                    "UPDATE ops SET requestBody=?,baseEtag=?,updated=? WHERE seq=?",
                    (canonical(body), expected_etag, now(), seq),
                )
            row["requestBody"], row["baseEtag"] = body, expected_etag
        if row["attempts"] >= 10:
            self.set_state(
                seq,
                "conflict",
                "Ten write attempts reached. Inspect the request and create a newer source version.",
            )
            return False
        with database(self.path) as con:
            con.execute(
                "UPDATE ops SET state='inflight',attempts=attempts+1,revision=revision+1,updated=? WHERE seq=?",
                (now(), seq),
            )
            self.log(con, seq, "write_started", "Exact request was persisted before sending.")
        headers = {"If-Match": row["baseEtag"]} if row["baseEtag"] else {"If-None-Match": "*"}
        try:
            response = self.call(
                "PUT",
                self.crm,
                f"/crm/{row['kind']}/{row['recordId']}",
                json=row["requestBody"],
                headers=headers,
            )
            gate = os.environ.get("CROSSWALK_TEST_AFTER_WRITE_GATE")
            if gate:
                Path(gate).write_text(str(seq))
                threading.Event().wait(30)
            if response.status_code == 200:
                receipt = self.verify_receipt(row, self.body(response))
                self.set_state(seq, "delivered", "Exact durable CRM receipt verified.", receipt)
                return True
            if response.status_code == 503:
                self.set_state(seq, "retry", "CRM refused before its write. Retry is available.")
            elif response.status_code in {409, 412, 422, 424}:
                self.set_state(
                    seq,
                    "conflict",
                    "CRM refused the planned version or conditional write. Compare the record.",
                )
            else:
                self.set_state(
                    seq,
                    "uncertain",
                    "The request may have committed. Reconcile its operation receipt; do not resend blindly.",
                )
        except Problem:
            self.set_state(
                seq, "uncertain", "No trustworthy acknowledgement. Reconcile before another write."
            )
        return False

    def deliver(self):
        def action():
            candidates = sorted(
                (o for o in self.snapshot()["operations"] if o["state"] in {"pending", "retry"}),
                key=lambda o: (o["kind"] != "customer", o["seq"]),
            )[:20]
            delivered = 0
            for op in candidates:
                delivered += self._deliver(op["seq"])
                current = next(o for o in self.snapshot()["operations"] if o["seq"] == op["seq"])
                if current["state"] in {"retry", "uncertain"}:
                    break
            return {"delivered": delivered}

        return self.locked(action)

    def checked(self, seq, revision, plan_hash, states):
        row = next((o for o in self.snapshot()["operations"] if o["seq"] == seq), None)
        if (
            not row
            or row["revision"] != revision
            or row["planHash"] != plan_hash
            or row["state"] not in states
        ):
            raise Problem("Operation changed. Reload before acting.")
        return row

    def reconcile(self, seq, revision, plan_hash):
        def action():
            row = self.checked(seq, revision, plan_hash, {"uncertain"})
            response = self.call("GET", self.crm, "/receipts/" + row["requestBody"]["operation"])
            if response.status_code == 404:
                self.set_state(
                    seq,
                    "retry",
                    "No durable operation receipt found. The same persisted key may be retried safely.",
                )
            elif response.status_code == 200:
                receipt = self.verify_receipt(row, self.body(response))
                self.set_state(
                    seq,
                    "delivered",
                    "Recovered the exact CRM receipt without another write.",
                    receipt,
                )
            else:
                raise Problem("Receipt service is unavailable. Operation remains uncertain.", 503)
            return {"reconciled": seq}

        return self.locked(action)

    def compare(self, seq):
        row = next((o for o in self.snapshot()["operations"] if o["seq"] == seq), None)
        if not row:
            raise Problem("Operation not found.", 404)
        response = self.call("GET", self.crm, f"/records/{row['kind']}/{row['recordId']}")
        if response.status_code not in {200, 404}:
            raise Problem("CRM comparison is unavailable.", 503)
        target = self.body(response) if response.status_code == 200 else None
        return {
            "operation": row,
            "target": target,
            "comparisonHash": digest({"planHash": row["planHash"], "target": target}),
        }

    def rebase(self, seq, revision, plan_hash, comparison_hash, note):
        def action():
            row = self.checked(seq, revision, plan_hash, {"conflict"})
            comparison = self.compare(seq)
            if comparison["comparisonHash"] != comparison_hash:
                raise Problem("CRM comparison changed. Inspect it again.")
            if not isinstance(note, str) or not 8 <= len(note.strip()) <= 300:
                raise Problem("A review reason must contain 8–300 characters.", 422)
            source = self.call("GET", self.source, f"/records/{row['kind']}/{row['recordId']}")
            current = self.body(source)
            if (
                source.status_code != 200
                or current.get("version") != row["sourceVersion"]
                or current.get("payload") != row["source"]
            ):
                raise Problem(
                    "A newer source version exists. Capture changes before resolving this conflict."
                )
            target = comparison["target"]
            if target and target.get("version", 0) >= row["sourceVersion"]:
                raise Problem(
                    "Destination source version is not older. Create a newer source version instead."
                )
            body = {
                "operation": "cw_"
                + digest({"seq": seq, "revision": row["revision"], "comparison": comparison_hash})[
                    :40
                ],
                "sourceVersion": row["sourceVersion"],
                "payload": row["payload"],
            }
            with database(self.path) as con:
                con.execute(
                    "UPDATE ops SET state='pending',reason='Reviewed replacement; delivery still requires an explicit action.',baseEtag=?,requestBody=?,attempts=0,revision=revision+1,updated=? WHERE seq=?",
                    (target["etag"] if target else None, canonical(body), now(), seq),
                )
                self.log(con, seq, "reviewed_replacement", note.strip())
            return {"reviewed": seq}

        return self.locked(action)

    def export(self, format):
        snapshot = self.snapshot()
        # Export covers only the observations known to this bridge, not unseen source changes.
        data = {
            "contract": snapshot["contract"],
            "cursor": snapshot["cursor"],
            "observedHighwater": snapshot["highwater"],
            "exportedAt": now(),
            "totalOperations": snapshot["totalOperations"],
            "windowLimit": 1000,
            "operations": snapshot["operations"],
            "journal": snapshot["journal"],
            "scope": "Owned reference integration; newest 1,000 observed operations and 400 journal events. Raw business fields and review notes may be sensitive.",
        }
        if format == "json":
            return json.dumps(data, indent=2, ensure_ascii=False)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "sequence",
                "kind",
                "external_id",
                "source_version",
                "state",
                "attempts",
                "destination_etag",
            ]
        )
        for o in snapshot["operations"]:
            values = [
                o["seq"],
                o["kind"],
                o["recordId"],
                o["sourceVersion"],
                o["state"],
                o["attempts"],
                o["receipt"]["etag"] if o["receipt"] else "",
            ]
            writer.writerow(
                [
                    "'" + v
                    if isinstance(v, str) and v[:1] in {"=", "+", "-", "@", "\t", "\r"}
                    else v
                    for v in values
                ]
            )
        return output.getvalue()
