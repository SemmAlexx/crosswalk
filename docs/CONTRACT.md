# Reference integration contract · 1.0

This document describes the two original APIs implemented in this repository.
It is not a HubSpot/Salesforce specification or a universal CRM connector.

## Direction and identity

`Source application → durable bridge → owned CRM` is one way. Customers and orders
have an explicit kind and an external ID of 1–48 ASCII letters, digits, hyphens or
underscores. Source and destination service identities and loopback URLs are
pinned in the bridge database. Replacing a reference database blocks existing
bridge work; start a fresh isolated bridge workspace instead of transferring old
receipts to a different destination.

Source records are versioned independently, starting at one. The source's global
change sequence is contiguous, append-only and never reset or compacted. A page
contains at most 100 events, a captured highwater and `hasMore`. Each page is
validated before one transaction stores its events and advances the cursor.
Out-of-order or missing sequences, discontinuous record versions, and inconsistent
highwater information leave that page uncommitted. A newer captured version
supersedes older unsent pending/retry/invalid/conflict versions. Uncertain or
inflight writes are retained and block a newer write for the same identity.

## Fixed fields

| Source customer | Destination customer | Rule |
| --- | --- | --- |
| `name` | `displayName` | 1–120 printable characters, trimmed |
| `email` | `email` | ASCII email shape, at most 160 characters; ownership not checked |
| `company` | `company` | 1–120 printable characters, trimmed |

| Source order | Destination order | Rule |
| --- | --- | --- |
| `customerId` | `customerExternalId` | Existing stable customer identity |
| `reference` | `reference` | 1–64 printable characters |
| `amount` | `amountMinor` | Exact decimal string with two fractional digits → integer minor units |
| `currency` | `currency` | USD, EUR or GBP; no conversion |

Amounts are 0.00–99999999.99. Numbers, negatives, exponent notation and ambiguous
precision are rejected. No payment, invoice issuance, tax calculation or currency
exchange occurs. Unexpected fields are rejected rather than silently dropped.
Source records may contain invalid business data; it is retained visibly, never
sent as a partially mapped destination record.

## Conditional writes and acknowledgements

A new record needs `If-None-Match: *`; an update needs the exact expected `If-Match`
ETag. These conditional request semantics follow
[HTTP Semantics, RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#name-if-match).
Each write binds one persisted operation key to the exact identity, payload and
source version. The owned CRM stores the record and its idempotency receipt in
one SQLite transaction. Reusing the same key/body returns the same receipt;
reusing it for another body fails.

The bridge persists the request and inflight state before sending. A receipt must
match the planned key, identity, source version and payload hash. A known 503 from
this owned service is explicitly **before commit** and retryable. Timeouts,
invalid acknowledgements or other ambiguous outcomes stay uncertain. The owned
lost-ack rehearsal actually commits, then returns HTTP 504. Reconciliation reads
`GET /receipts/{operation}` without another write. A missing receipt makes the
same saved operation key retryable; durable key deduplication still protects an
eventual replay. Do not assume another CRM assigns the same meaning to 503/504.

On operator startup, an inflight operation becomes uncertain. Startup performs no
automatic delivery or reconciliation. A separate explicitly started scheduler
may run capture/delivery passes; uncertain operations remain excluded.

## Reviewed replacement

An existing unowned destination or an independent edit is a conflict. Comparison
reads the actual destination. A reason of 8–300 characters, current operation
revision/plan hash and exact comparison hash are required. The source is re-read
before a review is saved; a newer uncaptured source version blocks that review.
A changed destination blocks stale review. The actual later write is conditional
again, protecting the interval between comparison and delivery.

Review does not itself send anything. A destination claiming an equal or newer
source version cannot be overridden by the old source version. Create a newer
source version after inspecting the values. There is no field-level merge or
two-way synchronization. A delivered receipt proves the historical write; a
manager may change the destination afterwards. The UI does not claim all current
CRM values continuously match all source values.

## Bounds and local operation

- 1,000 captured bridge events; 1,000 records in each owned reference service.
- At most 100 source events per capture; at most 20 candidate writes per delivery.
- A pass stops on a retryable/uncertain outcome; missing parents stay retryable.
- Ten attempted writes per operation before explicit conflict inspection/new version.
- 16 KiB command bodies; 4 KiB source payloads; reference responses limited to 2 MB
  after receipt by the fixed loopback adapter. This is not a hostile-internet
  streaming resource limit.
- The console shows all retained operations and the newest 400 journal entries.
- JSON exports include business fields and review notes. CSV exports contain
  identity/version/outcome metadata and neutralize leading formula characters.

These are single-operator macOS/Linux loopback services, without internet accounts
or authentication. Origin/host checks, local session/CSRF checks on the console,
SQLite transactions and an operator workspace lock are defense in depth for the
documented environment. They do not make the services safe to expose publicly.
