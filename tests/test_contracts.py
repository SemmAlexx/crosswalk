import json

import httpx
import pytest
from fastapi.testclient import TestClient

from crosswalk.app import create_app
from crosswalk.common import database, mapped
from crosswalk.pipeline import Pipeline, Problem, endpoint
from crosswalk.reference import create_reference

CUSTOMER = {"name": "Maya Reed", "email": "maya@example.test", "company": "Northline"}
ORDER = {"customerId": "c1", "reference": "N-01", "amount": "1240.50", "currency": "USD"}


@pytest.fixture
def bridge(tmp_path):
    with (
        TestClient(create_reference("source", tmp_path)) as source,
        TestClient(create_reference("crm", tmp_path)) as crm,
    ):

        def route(request):
            client = source if request.url.port == 19801 else crm
            return client.request(
                request.method,
                request.url.raw_path.decode(),
                headers=dict(request.headers),
                content=request.content,
            )

        client = httpx.Client(transport=httpx.MockTransport(route))
        engine = Pipeline(tmp_path, "http://127.0.0.1:19801", "http://127.0.0.1:19802", client)
        yield engine, source, crm
        engine.close()


def write(source, kind, key, payload, version=0):
    response = source.put(
        f"/source/{kind}/{key}", json={"payload": payload, "expectedVersion": version}
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "amount,expected",
    [("0.00", 0), ("1.01", 101), ("1240.50", 124050), ("99999999.99", 9999999999)],
)
def test_exact_minor_unit_conversion(amount, expected):
    assert mapped("order", {**ORDER, "amount": amount})["amountMinor"] == expected


@pytest.mark.parametrize(
    "amount", [1.2, True, "1.2", "-1.00", "1e2", "NaN", "001.00", "100000000.00"]
)
def test_unsafe_amounts_are_rejected(amount):
    with pytest.raises(ValueError):
        mapped("order", {**ORDER, "amount": amount})


@pytest.mark.parametrize(
    "change",
    [{"name": ""}, {"email": "not-an-email"}, {"company": "x\nreset"}, {"extra": "unmapped"}],
)
def test_invalid_customer_is_not_silently_mapped(change):
    with pytest.raises(ValueError):
        mapped("customer", {**CUSTOMER, **change})


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://localhost:8901",
        "http://127.0.0.1:8901/private",
        "http://user:pass@127.0.0.1:8901",
        "http://127.0.0.1:8901?token=x",
    ],
)
def test_only_explicit_loopback_adapter_endpoints(url):
    with pytest.raises(ValueError):
        endpoint(url)


def test_backfill_and_repeated_capture_do_not_duplicate(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    write(source, "order", "o1", ORDER)
    assert engine.pull()["captured"] == 2
    assert engine.pull()["captured"] == 0
    assert engine.deliver()["delivered"] == 2
    assert engine.deliver()["delivered"] == 0
    assert len(crm.get("/records").json()) == 2
    assert all(o["attempts"] == 1 for o in engine.snapshot()["operations"])


def test_invalid_source_retained_and_fixed_version_can_continue(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", {**CUSTOMER, "email": "invalid"})
    engine.pull()
    engine.deliver()
    assert engine.snapshot()["operations"][0]["state"] == "invalid"
    assert crm.get("/records").json() == []
    write(source, "customer", "c1", CUSTOMER, 1)
    engine.pull()
    engine.deliver()
    assert [o["state"] for o in engine.snapshot()["operations"]] == ["delivered", "superseded"]


def test_unavailable_is_retryable_and_restore_keeps_one_record(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    crm.post("/rehearsal", json={"fault": "unavailable"})
    engine.deliver()
    assert engine.snapshot()["operations"][0]["state"] == "retry"
    assert crm.get("/records").json() == []
    crm.post("/rehearsal", json={"fault": "none"})
    engine.deliver()
    row = engine.snapshot()["operations"][0]
    assert row["state"] == "delivered" and row["attempts"] == 2
    assert len(crm.get("/records").json()) == 1


def test_lost_ack_reconciles_without_second_write(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    crm.post("/rehearsal", json={"fault": "lost_ack"})
    engine.deliver()
    row = engine.snapshot()["operations"][0]
    assert row["state"] == "uncertain"
    assert len(crm.get("/records").json()) == 1
    engine.reconcile(row["seq"], row["revision"], row["planHash"])
    row = engine.snapshot()["operations"][0]
    assert row["state"] == "delivered" and row["attempts"] == 1


def test_new_version_cannot_bypass_old_uncertain_write(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    crm.post("/rehearsal", json={"fault": "lost_ack"})
    engine.deliver()
    write(source, "customer", "c1", {**CUSTOMER, "name": "Maya Updated"}, 1)
    engine.pull()
    engine.deliver()
    assert engine.snapshot()["operations"][0]["state"] == "pending"
    assert crm.get("/records/customer/c1").json()["version"] == 1


def test_crm_drift_requires_current_review_and_stale_review_is_rejected(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    engine.deliver()
    target = crm.get("/records/customer/c1").json()
    crm.post("/edit/customer/c1", json={"etag": target["etag"], "displayValue": "Manager value"})
    write(source, "customer", "c1", {**CUSTOMER, "name": "Source value"}, 1)
    engine.pull()
    engine.deliver()
    row = engine.snapshot()["operations"][0]
    assert row["state"] == "conflict" and row["attempts"] == 0
    compare = engine.compare(row["seq"])
    target = crm.get("/records/customer/c1").json()
    crm.post(
        "/edit/customer/c1", json={"etag": target["etag"], "displayValue": "New manager value"}
    )
    with pytest.raises(Problem):
        engine.rebase(
            row["seq"],
            row["revision"],
            row["planHash"],
            compare["comparisonHash"],
            "Verified approved source",
        )
    compare = engine.compare(row["seq"])
    engine.rebase(
        row["seq"],
        row["revision"],
        row["planHash"],
        compare["comparisonHash"],
        "Verified approved source",
    )
    with pytest.raises(Problem):
        engine.rebase(
            row["seq"],
            row["revision"],
            row["planHash"],
            compare["comparisonHash"],
            "Stale duplicate review",
        )
    engine.deliver()
    assert crm.get("/records/customer/c1").json()["payload"]["displayName"] == "Source value"


def test_newer_uncaptured_source_blocks_old_conflict_review(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    engine.deliver()
    target = crm.get("/records/customer/c1").json()
    crm.post("/edit/customer/c1", json={"etag": target["etag"], "displayValue": "Manager"})
    write(source, "customer", "c1", {**CUSTOMER, "name": "Version 2"}, 1)
    engine.pull()
    engine.deliver()
    row = engine.snapshot()["operations"][0]
    comparison = engine.compare(row["seq"])
    write(source, "customer", "c1", {**CUSTOMER, "name": "Version 3"}, 2)
    with pytest.raises(Problem):
        engine.rebase(
            row["seq"],
            row["revision"],
            row["planHash"],
            comparison["comparisonHash"],
            "Do not apply stale source",
        )


def test_source_version_cas_prevents_overwrite(bridge):
    _, source, _ = bridge
    write(source, "customer", "c1", CUSTOMER)
    assert (
        source.put(
            "/source/customer/c1", json={"expectedVersion": 0, "payload": CUSTOMER}
        ).status_code
        == 409
    )
    assert source.get("/records/customer/c1").json()["version"] == 1


def test_reference_key_cannot_bind_a_different_payload(bridge):
    _, _, crm = bridge
    body = {
        "operation": "test_operation",
        "sourceVersion": 1,
        "payload": mapped("customer", CUSTOMER),
    }
    first = crm.put("/crm/customer/c1", json=body, headers={"If-None-Match": "*"})
    assert first.status_code == 200
    repeat = crm.put("/crm/customer/c1", json=body, headers={"If-None-Match": "*"})
    assert repeat.json() == first.json()
    changed = {**body, "payload": {**body["payload"], "displayName": "Other"}}
    assert (
        crm.put("/crm/customer/c1", json=changed, headers={"If-None-Match": "*"}).status_code == 409
    )


def test_order_missing_parent_is_not_created(bridge):
    engine, source, crm = bridge
    write(source, "order", "o1", ORDER)
    engine.pull()
    engine.deliver()
    row = engine.snapshot()["operations"][0]
    assert row["state"] == "retry" and row["attempts"] == 0
    assert crm.get("/records").json() == []


def test_changed_reference_identity_blocks_receipt_transfer(bridge):
    engine, source, _ = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    with database(engine.root / "source.sqlite") as con:
        con.execute("UPDATE settings SET value='another_instance' WHERE key='instance'")
    with pytest.raises(Problem):
        engine.deliver()


def test_inflight_is_uncertain_on_restart_and_never_auto_replayed(bridge):
    engine, source, crm = bridge
    write(source, "customer", "c1", CUSTOMER)
    engine.pull()
    with database(engine.path) as con:
        con.execute("UPDATE ops SET state='inflight'")
    restarted = Pipeline(engine.root, engine.source, engine.crm, engine.client)
    assert restarted.snapshot()["operations"][0]["state"] == "uncertain"
    assert crm.get("/records").json() == []


def test_csv_export_neutralizes_formula_external_id(bridge):
    engine, source, _ = bridge
    write(source, "customer", "-formula", CUSTOMER)
    engine.pull()
    assert "'-formula" in engine.export("csv")
    assert json.loads(engine.export("json"))["totalOperations"] == 1


@pytest.mark.parametrize(
    "headers", [{"Origin": "https://unrelated.example"}, {"Host": "unrelated.example"}]
)
def test_reference_rejects_foreign_browser_or_host(bridge, headers):
    _, source, _ = bridge
    assert source.get("/records", headers=headers).status_code == 403


def test_operator_sessions_origin_and_body_boundaries(tmp_path):
    with TestClient(
        create_app(tmp_path, "http://127.0.0.1:19801", "http://127.0.0.1:19802", test=True)
    ) as client:
        assert client.post("/api/pull", json={}).status_code == 403
        workspace = client.get("/api/workspace")
        token = workspace.json()["csrf"]
        headers = {"X-Crosswalk-CSRF": token}
        assert (
            client.post(
                "/api/pull", json={}, headers={**headers, "Origin": "https://foreign.example"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/pull",
                content="x" * 17000,
                headers={**headers, "Content-Type": "application/json"},
            ).status_code
            == 413
        )
        assert client.post("/api/pull", json={"unknown": 1}, headers=headers).status_code == 422
        assert client.get("/api/workspace", headers={"Host": "foreign.example"}).status_code == 403
        assert (
            "HttpOnly" in workspace.headers["set-cookie"]
            and "SameSite=strict" in workspace.headers["set-cookie"]
        )


def test_malformed_upstream_page_preserves_cursor(tmp_path):
    def route(request):
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "role": "source" if request.url.port == 19801 else "crm",
                    "ready": True,
                    "instance": "fixed",
                },
            )
        return httpx.Response(
            200,
            json={
                "highwater": 2,
                "hasMore": False,
                "events": [
                    {"seq": 2, "kind": "customer", "id": "c1", "version": 1, "payload": CUSTOMER}
                ],
            },
        )

    engine = Pipeline(
        tmp_path,
        "http://127.0.0.1:19801",
        "http://127.0.0.1:19802",
        httpx.Client(transport=httpx.MockTransport(route)),
    )
    with pytest.raises(Problem):
        engine.pull()
    assert engine.snapshot()["cursor"] == 0 and engine.snapshot()["operations"] == []
    engine.close()
