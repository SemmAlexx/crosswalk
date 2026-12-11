"""Actual HTTP, separate SQLite services and one real owned-child SIGKILL."""

import argparse
import hashlib
import json
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from crosswalk.common import implementation_hash
from scripts.run_local import wait_ready

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / ".artifacts/native-proof"))
    parser.add_argument("--port", type=int, default=8904)
    args = parser.parse_args()
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=False)
    home = output / "workspace"
    home.mkdir(mode=0o700)
    for port in [args.port, args.port + 1, args.port + 2]:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    base = f"http://127.0.0.1:{args.port}"
    source = f"http://127.0.0.1:{args.port + 1}"
    crm = f"http://127.0.0.1:{args.port + 2}"
    children, logs, checks = [], [], []
    env = {
        **os.environ,
        "CROSSWALK_HOME": str(home),
        "CROSSWALK_SOURCE": source,
        "CROSSWALK_CRM": crm,
    }
    report = {
        "status": "running",
        "scope": "owned_original_synthetic_reference_services",
        "actualHttp": True,
        "separateSQLiteFiles": True,
        "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "implementationHash": implementation_hash(),
        "checks": checks,
        "crashCases": [],
    }

    def save():
        (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n")

    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        checks.append(name)
        save()

    def start(name, factory, port, role=None, gate=None):
        log = (output / (name + "-" + str(len(children)) + ".log")).open("w")
        logs.append(log)
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                factory,
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env={
                **env,
                **({"CROSSWALK_ROLE": role} if role else {}),
                **({"CROSSWALK_TEST_AFTER_WRITE_GATE": str(gate)} if gate else {}),
            },
            stdout=log,
            stderr=log,
        )
        children.append(child)
        wait_ready(
            f"http://127.0.0.1:{port}" + ("/api/health" if name == "operator" else "/health"), child
        )
        return child

    operator = None
    with (
        httpx.Client(base_url=base, trust_env=False, timeout=12) as client,
        httpx.Client(trust_env=False, timeout=5) as remote,
    ):

        def state():
            response = client.get("/api/workspace")
            response.raise_for_status()
            return response.json()

        def post(path, body=None, expected=200):
            token = state()["csrf"]
            response = client.post(
                "/api/" + path, json=body or {}, headers={"X-Crosswalk-CSRF": token}
            )
            assert response.status_code == expected, (path, response.status_code, response.text)
            return response.json()

        def op(seq):
            return next(o for o in state()["operations"] if o["seq"] == seq)

        def write(kind, key, payload, version=0):
            return post(f"source/{kind}/{key}", {"payload": payload, "expectedVersion": version})

        def values():
            return remote.get(crm + "/records").json()

        def action(seq):
            row = op(seq)
            return {"revision": row["revision"], "planHash": row["planHash"]}

        def customer(name="Rory West", email="rory@example.test"):
            return {"name": name, "email": email, "company": "West Archive"}

        try:
            start("source", "crosswalk.reference:create_reference", args.port + 1, "source")
            start("crm", "crosswalk.reference:create_reference", args.port + 2, "crm")
            subprocess.run(
                [sys.executable, "-m", "scripts.seed", "--source", source],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            operator = start("operator", "crosswalk.app:create_app", args.port)
            check(
                "actual_operator_matches_current_implementation_bytes",
                client.get("/api/health").json()["implementationHash"]
                == report["implementationHash"],
            )
            check(
                "independent_reference_instances_and_sqlite_files",
                remote.get(source + "/health").json()["instance"]
                != remote.get(crm + "/health").json()["instance"]
                and all((home / (x + ".sqlite")).exists() for x in ["source", "crm", "bridge"]),
            )
            check(
                "initial_capture_has_no_destination_side_effects",
                post("pull")["captured"] == 9 and len(values()) == 0,
            )
            check("invalid_source_is_visible_and_not_delivered", op(5)["state"] == "invalid")
            check(
                "backfill_delivers_customers_before_orders",
                post("deliver")["delivered"] == 8 and len(values()) == 8,
            )
            original_receipt = op(1)["receipt"]
            receipt_bytes = remote.get(crm + "/receipts/" + original_receipt["operation"]).content
            check(
                "minor_unit_amount_is_exact",
                remote.get(crm + "/records/order/or_201").json()["payload"]["amountMinor"]
                == 124050,
            )
            check(
                "repeat_capture_and_delivery_make_no_duplicates",
                post("pull")["captured"] == 0
                and post("deliver")["delivered"] == 0
                and len(values()) == 8,
            )
            repair = customer("Robin Vale", "robin@example.test")
            write("customer", "cu_105", repair, 1)
            check(
                "only_one_new_source_version_is_captured",
                post("pull")["captured"] == 1 and op(5)["state"] == "superseded",
            )
            check(
                "corrected_version_can_deliver",
                post("deliver")["delivered"] == 1 and len(values()) == 9,
            )
            target = remote.get(crm + "/records/customer/cu_101").json()
            post(
                "crm/customer/cu_101/edit",
                {"etag": target["etag"], "displayValue": "CRM manager value"},
            )
            write("customer", "cu_101", customer("Maya — approved source", "maya@example.test"), 1)
            post("pull")
            post("deliver")
            check(
                "independent_crm_edit_blocks_automatic_replacement",
                op(11)["state"] == "conflict" and op(11)["attempts"] == 0,
            )
            comparison = client.get("/api/operations/11/compare").json()
            target = comparison["target"]
            post(
                "crm/customer/cu_101/edit",
                {"etag": target["etag"], "displayValue": "CRM manager value, revised"},
            )
            review = {
                **action(11),
                "comparisonHash": comparison["comparisonHash"],
                "note": "Verified synthetic source; explicit replacement approved.",
            }
            post("operations/11/rebase", review, 409)
            check("stale_destination_comparison_is_rejected", op(11)["state"] == "conflict")
            comparison = client.get("/api/operations/11/compare").json()
            review = {
                **action(11),
                "comparisonHash": comparison["comparisonHash"],
                "note": "Verified synthetic source; explicit replacement approved.",
            }
            post("operations/11/rebase", review)
            post("operations/11/rebase", review, 409)
            check(
                "review_is_versioned_and_does_not_write_itself",
                op(11)["state"] == "pending"
                and remote.get(crm + "/records/customer/cu_101").json()["payload"]["displayName"]
                == "CRM manager value, revised",
            )
            check(
                "reviewed_conditional_replacement_delivers",
                post("deliver")["delivered"] == 1
                and remote.get(crm + "/records/customer/cu_101").json()["version"] == 2,
            )
            write(
                "order",
                "or_205",
                {
                    "customerId": "cu_101",
                    "reference": "NL-2042",
                    "amount": "1999.00",
                    "currency": "USD",
                },
            )
            post("pull")
            post("rehearsal", {"fault": "unavailable"})
            post("deliver")
            check(
                "actual_503_refusal_is_retryable_without_commit",
                op(12)["state"] == "retry" and len(values()) == 9,
            )
            post("rehearsal", {"fault": "none"})
            post("deliver")
            check(
                "healthy_manual_retry_delivers_once",
                op(12)["state"] == "delivered" and op(12)["attempts"] == 2 and len(values()) == 10,
            )
            write("customer", "cu_106", customer())
            post("pull")
            post("rehearsal", {"fault": "lost_ack"})
            post("deliver")
            check(
                "actual_commit_without_ack_is_uncertain",
                op(13)["state"] == "uncertain" and len(values()) == 11,
            )
            post("deliver")
            check("uncertain_request_is_not_blindly_replayed", op(13)["attempts"] == 1)
            post("operations/13/reconcile", {**action(13), "planHash": "stale"}, 409)
            post("operations/13/reconcile", action(13))
            check(
                "receipt_readback_recovers_without_a_second_write",
                op(13)["state"] == "delivered" and op(13)["attempts"] == 1,
            )
            write(
                "order",
                "or_201",
                {
                    "customerId": "cu_101",
                    "reference": "NL-2041",
                    "amount": "1300.25",
                    "currency": "USD",
                },
                1,
            )
            post("pull")
            operator.terminate()
            operator.wait(timeout=8)
            gate = output / "after-write-gate"
            operator = start("operator", "crosswalk.app:create_app", args.port, gate=gate)
            token = state()["csrf"]
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    client.post, "/api/deliver", json={}, headers={"X-Crosswalk-CSRF": token}
                )
                for _ in range(100):
                    if gate.exists():
                        break
                    time.sleep(0.05)
                check(
                    "real_child_reaches_after_write_before_local_receipt_barrier",
                    gate.exists() and gate.read_text() == "14",
                )
                check(
                    "crm_committed_before_operator_process_kill",
                    remote.get(crm + "/records/order/or_201").json()["version"] == 2,
                )
                operator.kill()
                operator.wait(timeout=5)
                try:
                    future.result(timeout=5)
                except httpx.HTTPError:
                    pass
            operator = start("operator", "crosswalk.app:create_app", args.port)
            check(
                "sigkill_restart_retains_uncertain_request",
                op(14)["state"] == "uncertain" and op(14)["attempts"] == 1,
            )
            check(
                "startup_does_not_automatically_replay",
                state()["operations"][0]["state"] == "uncertain" and len(values()) == 11,
            )
            post("operations/14/reconcile", action(14))
            check(
                "restart_receipt_reconciliation_does_not_repeat_write",
                op(14)["state"] == "delivered" and op(14)["attempts"] == 1 and len(values()) == 11,
            )
            report["crashCases"].append(
                {
                    "sequence": 14,
                    "actualSigkill": True,
                    "crmCommittedBeforeKill": True,
                    "afterRestart": "uncertain",
                    "automaticReplay": False,
                    "writeAttemptsAfterReconciliation": 1,
                }
            )
            check(
                "old_committed_receipt_survives_all_process_restarts",
                remote.get(crm + "/receipts/" + original_receipt["operation"]).content
                == receipt_bytes,
            )
            write("customer", "cu_107", customer("Lee Moss", "review-required"))
            post("pull")
            post("deliver")
            write("customer", "cu_108", customer("Sam Porter", "sam@example.test"))
            post("pull")
            check(
                "actual_final_workspace_retains_pending_and_invalid_items",
                op(15)["state"] == "invalid" and op(16)["state"] == "pending",
            )
            bad = client.post("/api/pull", json={})
            check("local_session_without_csrf_is_rejected", bad.status_code == 403)
            check(
                "foreign_origin_is_rejected",
                client.post(
                    "/api/pull",
                    json={},
                    headers={
                        "Origin": "https://foreign.example",
                        "X-Crosswalk-CSRF": state()["csrf"],
                    },
                ).status_code
                == 403,
            )
            current = state()
            current.pop("csrf", None)
            systems = client.get("/api/systems").json()
            comparisons = {
                str(o["seq"]): client.get(f"/api/operations/{o['seq']}/compare").json()
                for o in current["operations"]
            }
            evidence = output / "evidence"
            evidence.mkdir()
            files = {}
            for format in ["json", "csv"]:
                response = client.get("/api/export." + format)
                response.raise_for_status()
                data = response.content
                (evidence / ("reconciliation." + format)).write_bytes(data)
                files[format] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            exported = json.loads((evidence / "reconciliation.json").read_text())
            check(
                "actual_export_reconciles_all_observed_source_events",
                exported["cursor"] == 16
                and len(exported["operations"]) == 16
                and exported["totalOperations"] == 16,
            )
            snapshot = {
                "readOnly": True,
                "state": current,
                "systems": systems,
                "comparisons": comparisons,
                "curation": {
                    "actualHttpEvidence": True,
                    "scope": "Actual native HTTP operations against three owned processes and three independent SQLite files. All business records and review text are original synthetic examples.",
                },
            }
            (output / "snapshot.json").write_text(
                json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
            )
            report.update(
                {
                    "status": "passed",
                    "nativeCheckCount": len(checks),
                    "capturedEvents": 16,
                    "sourceRecords": len(systems["source"]["records"]),
                    "crmRecords": len(systems["crm"]["records"]),
                    "exports": files,
                    "boundary": "Original local reference APIs; no external CRM, client account, production deployment, live payment or third-party API equivalence is claimed.",
                }
            )
            save()
            print(
                json.dumps(
                    {
                        "status": "passed",
                        "nativeChecks": len(checks),
                        "actualProcessCrashCases": len(report["crashCases"]),
                        "capturedEvents": 16,
                        "crmRecords": len(values()),
                    }
                ),
                flush=True,
            )
        except BaseException:
            report["status"] = "failed"
            save()
            raise
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=7)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=3)
            for log in logs:
                log.close()


if __name__ == "__main__":
    main()
