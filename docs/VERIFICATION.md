# Verification conditions

The Python contract suite currently contains **38 passing cases**. It covers exact
decimal mapping, unsafe data rejection, source/destination version guards,
duplicate capture and delivery, relationship ordering, lost acknowledgements,
retryable refusal, stale comparison/review, changed reference identity, startup
uncertainty, CSV formula neutralization, operator session/origin/body boundaries
and malformed upstream sequence refusal. Contract tests use actual SQLite and
in-process test clients/HTTP transports; they are not claimed as network tests.

[NATIVE_VERIFICATION.json](NATIVE_VERIFICATION.json) contains **28 checks** against
real HTTP servers and three independent SQLite files. The script genuinely kills
its own operator after a destination commit and before the operator records its
receipt. The recovered state, no-replay condition, original receipt and unchanged
write-attempt count are checked. The committed implementation fingerprint hashes
the exact four Python application files used by that run.

The Chromium workflow suite exercises initial backfill, source correction, new
record creation, lost-ack reconciliation, reviewed conflicts, a real reference
503, actual JSON/CSV downloads, keyboard dialog behavior, long records across
three views/four widths, and the disabled public viewer. It runs with one worker,
zero retries and Chromium sandboxing enabled on the CI runner. Read the completed
workflow for the exact tested source commit and results.

Native browser verification also checks actual source correction/delivery and
responsive layout. Its final measurements are in RESPONSIVE_VERIFICATION.json.
Captures in `docs/images` come from the actual local application, not a mockup.
The public snapshot comes from the independent native proof workspace; differences
in its record counts are intentional and disclosed.

No external CRM account, paid API, production deployment, internet-authentication
posture, payment execution, throughput benchmark or zero-data-loss guarantee
outside the documented reference contract is claimed. SQLite and Python versions
in the native record describe the actual host. One development TestClient
deprecation warning does not replace or affect the separate native HTTP proof.
