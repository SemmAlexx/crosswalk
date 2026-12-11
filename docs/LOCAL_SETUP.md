# Local setup

Use Python 3.13, Node 26/npm 11, macOS or Linux, three free loopback ports and a
trusted local operating-system account. No paid hosting, CRM subscription or API
key is needed. The source, bridge and reference CRM are independent SQLite stores
inside the private `.crosswalk/` directory.

From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
.venv/bin/python -m scripts.run_local
```

Open http://127.0.0.1:8900/. The launcher creates its original fixture only when
the source database did not exist before launch. It starts only its own source
(8901), CRM (8902) and operator (8900); an occupied port causes refusal. Existing
edits are never replaced by the fixture. Ctrl-C stops only those owned children.

1. Choose **Capture changes**. Nine source events appear; no CRM record is created.
2. Choose **Deliver ready**. Four customers and four related orders arrive. One
   intentionally malformed email remains visible as invalid.
3. In **Connected records**, edit source `cu_105` and give it
   `robin@example.test`. Save, capture and deliver. The older invalid version is
   superseded; the corrected customer arrives once.
4. Open a delivered row to inspect its mapping and actual destination receipt.
5. Make an independent CRM edit, then a newer source edit for the same customer.
   After capture/delivery the destination value is protected as a conflict.
   Compare, explain a replacement and explicitly deliver the reviewed version.
6. For a pending new record, use **failure rehearsal** to choose an actual
   pre-commit 503 refusal or one commit with a lost acknowledgement. A 503 is
   retryable after restoring the reference. An uncertain request first needs
   **Reconcile acknowledgement**. The rehearsal affects only the owned CRM.
7. Download the observed JSON reconciliation or CSV ledger. Treat exports as
   private when replacing synthetic examples with your own business data.

An optional separate scheduler is explicitly started and stopped by the operator:

```sh
.venv/bin/python -m scripts.sync_once --watch 30
```

It captures one page and attempts one delivery pass every 30 seconds. It does not
auto-review conflicts or replay uncertain writes. Without `--watch`, it runs once.

To use a separate workspace or ports:

```sh
.venv/bin/python -m scripts.run_local --home .artifacts/my-workspace --port 8930 --source-port 8931 --crm-port 8932
.venv/bin/python -m scripts.sync_once --operator http://127.0.0.1:8930
```

For frontend changes, rebuild with `npm --prefix frontend run build` and reload
the operator page. All supported workflow checks use the production frontend
served by the same local origin as the API.

## Reproduce the difficult path

```sh
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.verify_native
```

Native verification requires free 8904–8906, a fresh output directory and
permission to terminate its own child processes. It creates only original
synthetic input, kills only its own operator at a declared barrier, restarts it,
verifies receipts, exports results, and stops all its own children in cleanup.
It refuses to overwrite prior evidence. Use `--out .artifacts/native-second`
for another run and `--port 8940` to choose a different consecutive triple.

The committed public walkthrough is made from the completed native evidence,
without running a backend online:

```sh
node scripts/build-showcase.mjs
```

Serve `.artifacts/showcase-site/` with an ordinary local static server to inspect
the read-only captured state. Do not publish `.crosswalk`, `.artifacts`, tokens,
database files or real business records. The documented local workflow does not
require modifying any other project or service.
