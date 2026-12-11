# From daily copying to inspectable delivery

Crosswalk is an original, self-initiated portfolio product developed with AI
assistance. It is not customer work, an Upwork contract or a production CRM rollout.

The business problem is concrete: a source application owns customers and orders,
while a sales team uses another record system. Manual copying can miss an order,
duplicate a customer or hide a failed delivery. A useful small integration needs
to show both successful writes and records needing attention, rather than simply
returning a green success banner for an entire batch.

This release deliberately implements one bounded source/destination contract
well. Initial capture prepares an existing base without a destination write.
Conditional delivery preserves stable external identities. Later source versions
are separate observations. A CRM edit creates a visible conflict, and a missing
acknowledgement remains a reconciliation problem until evidence resolves it.

The native case uses only original synthetic data. Nine initial source events
produce eight destination records and one visible invalid email. Fixing that
email, reviewing a real independent CRM edit, restoring a pre-commit outage and
recovering a lost acknowledgement then exercise the operational path. Finally,
the operator is genuinely killed after a destination commit. Its restart records
uncertainty, and readback verifies the original operation without another write.

The final captured workspace has 16 observed events, 13 current source records and
11 current destination records, plus intentionally pending and invalid items. The
downloadable reconciliation records actual observations, including historical
receipts; it does not claim continuous equivalence of all source and destination
values or any unobserved upstream change.

For a client integration, the next boundary would be their approved test accounts,
API schema, authentication, source change feed, idempotency/receipt semantics,
pagination, rate limits and failure behavior. Those facts control the adapter and
acceptance test. They cannot be inferred from this owned reference CRM.
