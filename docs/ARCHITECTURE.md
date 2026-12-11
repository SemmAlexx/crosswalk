# Architecture

```mermaid
flowchart LR
    A[Owned source REST app] --> B[Capture and validate a page]
    B --> C[(Bridge cursor and durable outbox)]
    C --> D[Inspect destination and conditional PUT]
    D --> E[Owned reference CRM]
    E --> F[(Record plus operation receipt)]
    F --> G[Verify acknowledgement or reconcile]
    G --> C
    H[React operator desk] --> B
    H --> D
```

Each service has a distinct SQLite file. The source owns records and its append-only
change journal. The bridge owns captured immutable source events, mapped payloads,
planned writes, state revisions, receipts and the bounded journal. The destination
owns actual CRM records and durable deduplication receipts. No transaction spans
both applications; persisted intent, conditional requests and receipt reconciliation
handle the resulting uncertainty explicitly.

Only one operator process owns a bridge workspace through an advisory file lock.
A process mutex serializes capture, delivery, reconciliation and review. Reference
source edits use expected-version checks, and independent CRM edits use exact ETags.
SQLite `BEGIN IMMEDIATE`, foreign-key enforcement, WAL and FULL synchronization
protect the local transactions. Connections are explicitly closed.

There is no hidden event bus, paid model, background replay or external account.
The optional scheduler calls the same local session/CSRF-protected HTTP endpoints
as the UI. It is a separate process started by an operator, so restart behavior
remains visible and explicit.

The read-only public viewer is the same React UI compiled with mutation disabled.
Its state, source/CRM observations, comparisons, JSON and CSV came from native HTTP
verification. No browser request on the public site processes files, writes a CRM
record, creates an account or triggers a remote integration.
