# Crosswalk

**Customer and order sync that leaves a trail.**

Move an existing customer base across, capture later changes and inspect what the
destination actually acknowledged. Crosswalk is a complete local reference
integration: a Python sync engine, a React operator desk and two independent
original REST applications, each backed by its own SQLite file.

[Inspect actual recorded results](https://semmalexx.github.io/crosswalk/) ·
[Run locally](docs/LOCAL_SETUP.md) · [Read the integration contract](docs/CONTRACT.md)

![Actual Crosswalk operator after a source correction and verified CRM delivery](docs/images/workbench.jpg)

## The job it does

- **Backfill first, then changes.** A monotonically ordered source journal feeds a
  durable outbox. Capturing a page and advancing its cursor is one transaction.
  Repeating a capture does not invent another operation.
- **Map a relationship.** Customers become CRM contacts with stable external IDs;
  orders reference those IDs. Decimal strings become exact integer minor units.
  A missing parent prevents an order write.
- **Keep the difficult outcomes visible.** Invalid source data stays in the
  workbench. A known pre-commit refusal is retryable; an untrustworthy
  acknowledgement is uncertain until its durable operation receipt is checked.
- **Protect independent CRM work.** Existing or edited values require comparison.
  A reasoned replacement review binds the source version, operation revision and
  exact current destination fingerprint. Delivery is a separate conditional write.
- **Keep evidence.** Actual JSON and CSV downloads include observed version
  outcomes, destination receipts and the bounded operational journal.

The interface can create/edit source records, make an independent reference CRM
edit, compare values, review a conflict and deliberately rehearse real HTTP
failures. No outcome badge is backed by a fabricated timer or random metric.

## Inspect the difficult path

The committed [native verification](docs/NATIVE_VERIFICATION.json) records **28
checks over real HTTP**, three independent processes and three SQLite files.
One real SIGKILL lands after the CRM commits but before the operator stores its
receipt. On restart the request stays uncertain; explicit reconciliation finds
the original receipt without a second write. Initial delivery, a lost
acknowledgement, a 503 refusal, stale review rejection and an independent CRM edit
are exercised against the actual reference service.

The public viewer contains the resulting **16 captured source events**, **13
current source records** and **11 current CRM records**, with an intentionally
pending customer and an invalid record. It is read-only recorded evidence. The
complete backend runs locally.

![Actual version mapping and verified destination receipt](docs/images/comparison.jpg)

## Run the release

Requires Python 3.13, Node 26/npm 11 and macOS or Linux. The three default loopback
ports are 8900, 8901 and 8902; the launcher refuses occupied ports.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
.venv/bin/python -m scripts.run_local
```

Open **http://127.0.0.1:8900/**. The launcher seeds nine original synthetic records
only for a fresh source database. Capture changes, inspect the invalid record,
then deliver ready versions. Stop with Ctrl-C; only the launcher's own children
are managed. Existing workspace edits are preserved on the next launch.

For an explicit repeating local sync, in a second terminal:

```sh
.venv/bin/python -m scripts.sync_once --watch 30
```

That process pulls one page and delivers one bounded pass every 30 seconds until
stopped. No scheduler or replay is automatically enabled at operator startup.

## A precise boundary

This release implements **one-way, fixed customer/order mappings** and a maximum
of **1,000 captured source events**. It has no deletion sync, arbitrary mapping
designer, two-way merge, external webhook receiver or internet authentication.
The source journal must be contiguous and append-only. The owned CRM contract
provides conditional writes and durable idempotency receipts; these guarantees
must be checked for any future adapter.

The reference CRM is original code, not HubSpot, Salesforce or a customer's
account. No production deployment, customer engagement or equivalence with a
third-party API is claimed. Business fields and review notes remain private
workspace data unless the operator explicitly exports them. All committed people,
companies, orders and review text are original synthetic examples.

## Checks and attribution

```sh
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.verify_native
npm --prefix frontend run check
```

Chromium workflows run in CI against the three actual services with the Chromium
sandbox enabled; see [verification conditions](docs/VERIFICATION.md).
[Source/target API details](docs/CONTRACT.md), [architecture](docs/ARCHITECTURE.md)
and [original case study](docs/CASE_STUDY.md) describe the implementation and limits.

Original application/UI/fixtures: [MIT](LICENSE), developed with AI assistance.
Exact dependency records and upstream declarations are in
[the dependency inventory](docs/DEPENDENCY_INVENTORY.json) and
[THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt). The source release excludes
credentials, private databases, environments, dependencies and build directories.
