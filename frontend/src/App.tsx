import { useEffect, useState, type FormEvent } from "react";
import type {
  BusinessRecord,
  Comparison,
  Fields,
  Kind,
  Op,
  Showcase,
  Systems,
  Workspace,
} from "./types";

const readOnly = import.meta.env.VITE_PUBLIC_SHOWCASE === "true";
const label = (value: string) => value.replaceAll("_", " ");
const when = (value: string) =>
  new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
const display = (record: BusinessRecord) =>
  String(
    record.payload.name ??
      record.payload.displayName ??
      record.payload.reference ??
      record.id,
  );
const columns: Record<
  Kind,
  { source: string; target: string; label: string }[]
> = {
  customer: [
    { source: "name", target: "displayName", label: "Customer name" },
    { source: "email", target: "email", label: "Email" },
    { source: "company", target: "company", label: "Company" },
  ],
  order: [
    {
      source: "customerId",
      target: "customerExternalId",
      label: "Customer ID",
    },
    { source: "reference", target: "reference", label: "Order reference" },
    { source: "amount", target: "amountMinor", label: "Amount → minor units" },
    { source: "currency", target: "currency", label: "Currency" },
  ],
};
const emptySystems: Systems = {
  source: { ready: false, records: [] },
  crm: { ready: false, records: [] },
};

export default function App() {
  const [state, setState] = useState<Workspace | null>(null),
    [systems, setSystems] = useState<Systems>(emptySystems),
    [showcase, setShowcase] = useState<Showcase | null>(null);
  const [view, setView] = useState("Workbench"),
    [query, setQuery] = useState(""),
    [filter, setFilter] = useState("all"),
    [selection, setSelection] = useState<number | null>(null),
    [comparison, setComparison] = useState<Comparison | null>(null);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [note, setNote] = useState("");
  const [editor, setEditor] = useState<{
    kind: Kind;
    id: string;
    version: number;
    payload: Fields;
    fresh: boolean;
  } | null>(null);
  const [crmEditor, setCrmEditor] = useState<BusinessRecord | null>(null),
    [crmValue, setCrmValue] = useState("");
  const [rehearsal, setRehearsal] = useState(false),
    [fault, setFault] = useState("none");

  useEffect(() => {
    if (!editor && !crmEditor && !rehearsal) return;
    const prior = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    const focusables = () => [
      ...(dialog?.querySelectorAll<HTMLElement>(
        "button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href]",
      ) ?? []),
    ];
    focusables()[0]?.focus();
    const handle = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        setEditor(null);
        setCrmEditor(null);
        setRehearsal(false);
      }
      if (event.key === "Tab") {
        const controls = focusables(),
          first = controls[0],
          last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener("keydown", handle);
    return () => {
      document.removeEventListener("keydown", handle);
      prior?.focus();
    };
  }, [editor !== null, crmEditor !== null, rehearsal, busy]);

  useEffect(() => {
    if (selection !== null && window.matchMedia("(max-width: 850px)").matches) {
      document
        .querySelector(".record-detail")
        ?.scrollIntoView({ block: "start", behavior: "instant" });
    }
  }, [selection]);

  async function get<T>(path: string): Promise<T> {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok)
      throw Error(
        (await response.json()).detail ?? "Could not load the workspace.",
      );
    return response.json();
  }
  async function refresh() {
    const [next, refs] = await Promise.all([
      get<Workspace>("/api/workspace"),
      get<Systems>("/api/systems"),
    ]);
    setState(next);
    setSystems(refs);
    return next;
  }
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        if (readOnly) {
          const snap = await get<Showcase>("./snapshot.json");
          if (!snap.readOnly || !snap.curation.actualHttpEvidence)
            throw Error("Actual recorded evidence is unavailable.");
          if (active) {
            setShowcase(snap);
            setState(snap.state);
            setSystems(snap.systems);
          }
        } else {
          const [next, refs] = await Promise.all([
            get<Workspace>("/api/workspace"),
            get<Systems>("/api/systems"),
          ]);
          if (active) {
            setState(next);
            setSystems(refs);
          }
        }
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  async function command(path: string, body: unknown, message: string) {
    if (readOnly || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Crosswalk-CSRF": state?.csrf ?? "",
        },
        body: JSON.stringify(body),
      });
      const result = await response.json();
      if (!response.ok)
        throw Error(result.detail ?? "Action could not be completed.");
      await refresh();
      setNotice(message);
      setComparison(null);
      setNote("");
      return true;
    } catch (e) {
      setError((e as Error).message);
      try {
        await refresh();
      } catch {
        /* Keep the observed state if the operator is unreachable. */
      }
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function inspect(op: Op) {
    setSelection(op.seq);
    setNote("");
    setComparison(null);
    setError("");
    try {
      setComparison(
        readOnly
          ? (showcase?.comparisons[String(op.seq)] ?? {
              operation: op,
              target: null,
              comparisonHash: "",
            })
          : await get<Comparison>(`/api/operations/${op.seq}/compare`),
      );
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const selected = state?.operations.find((o) => o.seq === selection) ?? null;
  const ops = state?.operations ?? [];
  const filtered = ops.filter(
    (o) =>
      (filter === "all" || o.state === filter) &&
      `${o.recordId} ${o.kind} ${Object.values(o.source).join(" ")} ${o.state}`
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  const latest = ops.filter(
    (o) =>
      !ops.some(
        (n) => n.kind === o.kind && n.recordId === o.recordId && n.seq > o.seq,
      ),
  );
  const counts = {
    delivered: latest.filter((o) => o.state === "delivered").length,
    ready: latest.filter((o) => ["pending", "retry"].includes(o.state)).length,
    attention: ops.filter((o) =>
      ["invalid", "uncertain", "conflict"].includes(o.state),
    ).length,
  };
  function newRecord(kind: Kind) {
    setEditor({
      kind,
      id: "",
      version: 0,
      payload:
        kind === "customer"
          ? { name: "", email: "", company: "" }
          : { customerId: "", reference: "", amount: "0.00", currency: "USD" },
      fresh: true,
    });
  }
  async function saveSource(event: FormEvent) {
    event.preventDefault();
    if (!editor) return;
    const ok = await command(
      `/api/source/${editor.kind}/${encodeURIComponent(editor.id)}`,
      { expectedVersion: editor.version, payload: editor.payload },
      "Source version saved. Capture changes to bring it into the bridge.",
    );
    if (ok) setEditor(null);
  }
  async function saveCrm(event: FormEvent) {
    event.preventDefault();
    if (!crmEditor) return;
    const ok = await command(
      `/api/crm/${crmEditor.kind}/${crmEditor.id}/edit`,
      { etag: crmEditor.etag, displayValue: crmValue },
      "Independent CRM edit saved. Its new fingerprint will guard the next write.",
    );
    if (ok) setCrmEditor(null);
  }

  return (
    <>
      <header className="mast">
        <a
          className="brand"
          href={readOnly ? "https://semmalexx.github.io/" : "/"}
        >
          <span className="brand-mark" aria-hidden="true">
            ⇄
          </span>
          crosswalk<span className="wordmark-note">A LITTLE LESS MANUAL.</span>
        </a>
        <nav aria-label="Workspace">
          {["Workbench", "Connected records", "Journal"].map((v) => (
            <button
              key={v}
              className={view === v ? "active" : ""}
              onClick={() => setView(v)}
            >
              {v}
            </button>
          ))}
        </nav>
        <span className="workspace-pill">
          <i />
          {readOnly ? "Recorded workspace" : "Local workspace"}
        </span>
      </header>
      <div className="scope-bar">
        <span>
          {readOnly
            ? "Actual synthetic HTTP evidence · Read-only viewer"
            : "Two owned reference services · Loopback only"}
        </span>
        <a href="https://github.com/SemmAlexx/crosswalk/blob/main/docs/LOCAL_SETUP.md">
          {readOnly ? "Run the complete integration ↗" : "Setup & scope ↗"}
        </a>
      </div>
      <main>
        <section className="heading">
          <div>
            <p className="eyebrow">
              CUSTOMERS & ORDERS / ONE WAY, WITH A TRAIL
            </p>
            <h1>
              {view === "Workbench" ? (
                <>
                  Keep both sides
                  <br />
                  <em>in step.</em>
                </>
              ) : view === "Connected records" ? (
                <>
                  Different systems.
                  <br />
                  <em>Shared facts.</em>
                </>
              ) : (
                <>
                  A small action.
                  <br />
                  <em>A clear record.</em>
                </>
              )}
            </h1>
          </div>
          <div className="heading-copy">
            <p>
              {view === "Workbench"
                ? "Bring existing records across. Capture what changes. Know which writes arrived, and which need a second look."
                : view === "Connected records"
                  ? "Inspect the actual source and destination. Source edits make new versions; CRM edits change the destination fingerprint."
                  : "Every captured version, attempted write and reviewed conflict leaves an inspectable entry. Nothing is silently replayed."}
            </p>
            <span className="quiet">Python · REST APIs · React · SQLite</span>
          </div>
        </section>
        {error && (
          <div role="alert" className="message error">
            {error}
            <button onClick={() => setError("")} aria-label="Dismiss error">
              ×
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="message success">
            {notice}
          </div>
        )}
        {!state ? (
          <section className="empty">
            <h2>Opening the workspace…</h2>
            <p>Loading actual captured state.</p>
          </section>
        ) : (
          <>
            <section
              className="connection-strip"
              aria-label="Observed sync coverage"
            >
              <div className="system-name">
                <span className="system-icon">S</span>
                <div>
                  <strong>Source app</strong>
                  <small>
                    {systems.source.ready
                      ? `${systems.source.records.length} current records`
                      : "Unavailable"}
                  </small>
                </div>
              </div>
              <div className="connection-line">
                <span>
                  captured cursor <b>{state.cursor}</b> / {state.highwater}
                </span>
                <span className="line" />
                <span>explicit, conditional writes →</span>
              </div>
              <div className="system-name">
                <span className="system-icon crm">C</span>
                <div>
                  <strong>Reference CRM</strong>
                  <small>
                    {systems.crm.ready
                      ? `${systems.crm.records.length} current records`
                      : "Unavailable"}
                  </small>
                </div>
              </div>
            </section>
            {view === "Workbench" && (
              <>
                <div className="summary-row">
                  <div>
                    <span className="summary-number">
                      {counts.delivered.toString().padStart(2, "0")}
                    </span>
                    <span>
                      Latest versions
                      <br />
                      <strong>receipt verified</strong>
                    </span>
                  </div>
                  <div>
                    <span className="summary-number">
                      {counts.ready.toString().padStart(2, "0")}
                    </span>
                    <span>
                      Latest versions
                      <br />
                      <strong>ready or retryable</strong>
                    </span>
                  </div>
                  <div>
                    <span className="summary-number attention">
                      {counts.attention.toString().padStart(2, "0")}
                    </span>
                    <span>
                      Observed versions
                      <br />
                      <strong>need attention</strong>
                    </span>
                  </div>
                  <p>
                    Receipts prove a past write.
                    <br />
                    Open a record to compare its current CRM value.
                  </p>
                </div>
                <section className="workbench">
                  <div className="section-top">
                    <div>
                      <p className="eyebrow">THE TRANSFER DESK</p>
                      <h2>Every record accounted for.</h2>
                    </div>
                    <div className="actions">
                      <button
                        disabled={readOnly || busy}
                        onClick={() =>
                          command(
                            "/api/pull",
                            {},
                            "Source page captured atomically. Existing versions were not duplicated.",
                          )
                        }
                      >
                        Capture changes <span>↓</span>
                      </button>
                      <button
                        className="primary"
                        disabled={readOnly || busy || !counts.ready}
                        onClick={() =>
                          command(
                            "/api/deliver",
                            {},
                            "Delivery pass finished. Inspect each record’s receipt or next action.",
                          )
                        }
                      >
                        {busy ? "Working…" : "Deliver ready"} <span>↗</span>
                      </button>
                    </div>
                  </div>
                  <div className="toolbar">
                    <label className="search-label">
                      Find a record
                      <input
                        aria-label="Find a record"
                        placeholder="Name, reference or external ID"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                      />
                    </label>
                    <label>
                      Show
                      <select
                        aria-label="Filter operations"
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                      >
                        <option value="all">All outcomes</option>
                        {[
                          "pending",
                          "delivered",
                          "retry",
                          "uncertain",
                          "conflict",
                          "invalid",
                          "superseded",
                        ].map((s) => (
                          <option key={s} value={s}>
                            {label(s)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <span className="count">
                      {filtered.length} of {ops.length} observed versions
                    </span>
                  </div>
                  <div
                    className={
                      selected ? "desk-grid has-selection" : "desk-grid"
                    }
                  >
                    <div className="table-scroll">
                      <table className="records-table">
                        <thead>
                          <tr>
                            <th>Record / source identity</th>
                            <th>Version</th>
                            <th>Outcome</th>
                            <th>Write attempts</th>
                            <th>
                              <span className="sr-only">Inspect</span>
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {filtered.map((op) => (
                            <tr
                              key={op.seq}
                              className={selection === op.seq ? "selected" : ""}
                            >
                              <td>
                                <span className="record-kind">
                                  {op.kind === "customer" ? "○" : "▱"} {op.kind}
                                </span>
                                <strong>
                                  {String(
                                    op.source.name ??
                                      op.source.reference ??
                                      op.recordId,
                                  )}
                                </strong>
                                <code>
                                  {op.recordId} · event {op.seq}
                                </code>
                              </td>
                              <td>
                                <span className="version">
                                  v{op.sourceVersion}
                                </span>
                              </td>
                              <td>
                                <span className={`status ${op.state}`}>
                                  {label(op.state)}
                                </span>
                              </td>
                              <td>{op.attempts.toString().padStart(2, "0")}</td>
                              <td>
                                <button
                                  className="text-button"
                                  aria-label={`Inspect event ${op.seq}`}
                                  onClick={() => inspect(op)}
                                >
                                  Open ↗
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {!filtered.length && (
                        <div className="empty">
                          <h3>
                            {ops.length
                              ? "No matching records."
                              : "Start with what is already there."}
                          </h3>
                          <p>
                            {ops.length
                              ? "Try another name, ID or outcome."
                              : "Capture the first source page to prepare a backfill. This does not write to the CRM."}
                          </p>
                        </div>
                      )}
                    </div>
                    {selected && (
                      <aside
                        className="record-detail"
                        aria-label="Record comparison"
                      >
                        <div className="detail-heading">
                          <span className="eyebrow">
                            EVENT {selected.seq} / v{selected.sourceVersion}
                          </span>
                          <button
                            className="icon-button"
                            aria-label="Close comparison"
                            onClick={() => {
                              setSelection(null);
                              setComparison(null);
                            }}
                          >
                            ×
                          </button>
                        </div>
                        <h3>
                          {String(
                            selected.source.name ??
                              selected.source.reference ??
                              selected.recordId,
                          )}
                        </h3>
                        <code>{selected.recordId}</code>
                        <p className="reason">{selected.reason}</p>
                        <span className={`status ${selected.state}`}>
                          {label(selected.state)}
                        </span>
                        <h4>The mapping</h4>
                        {columns[selected.kind].map((c) => (
                          <div className="mapping-row" key={c.source}>
                            <span>{c.label}</span>
                            <div>
                              <strong>
                                {String(selected.source[c.source] ?? "—")}
                              </strong>
                              <i>→</i>
                              <strong>
                                {String(
                                  selected.payload?.[c.target] ?? "Rejected",
                                )}
                              </strong>
                            </div>
                          </div>
                        ))}
                        {comparison && (
                          <>
                            <h4>Current CRM → planned value</h4>
                            <div className="comparison-values">
                              {Object.entries(selected.payload ?? {}).map(
                                ([key, value]) => (
                                  <div
                                    key={key}
                                    className={
                                      comparison.target?.payload[key] !== value
                                        ? "difference"
                                        : ""
                                    }
                                  >
                                    <span>{key}</span>
                                    <del>
                                      {String(
                                        comparison.target?.payload[key] ??
                                          "Not present",
                                      )}
                                    </del>
                                    <strong>{String(value)}</strong>
                                  </div>
                                ),
                              )}
                            </div>
                            {selected.state === "conflict" && (
                              <form
                                onSubmit={async (e) => {
                                  e.preventDefault();
                                  await command(
                                    `/api/operations/${selected.seq}/rebase`,
                                    {
                                      revision: selected.revision,
                                      planHash: selected.planHash,
                                      comparisonHash: comparison.comparisonHash,
                                      note,
                                    },
                                    "Replacement reviewed. Deliver ready to send this exact conditional request.",
                                  );
                                }}
                              >
                                <label>
                                  Reason for replacing the CRM value
                                  <textarea
                                    aria-label="Replacement reason"
                                    required
                                    minLength={8}
                                    maxLength={300}
                                    value={note}
                                    disabled={readOnly || busy}
                                    onChange={(e) => setNote(e.target.value)}
                                  />
                                </label>
                                <button
                                  className="primary full"
                                  disabled={
                                    readOnly || busy || note.trim().length < 8
                                  }
                                >
                                  Review replacement
                                </button>
                              </form>
                            )}
                          </>
                        )}
                        {selected.state === "uncertain" && (
                          <button
                            className="primary full"
                            disabled={readOnly || busy}
                            onClick={() =>
                              command(
                                `/api/operations/${selected.seq}/reconcile`,
                                {
                                  revision: selected.revision,
                                  planHash: selected.planHash,
                                },
                                "Operation receipt checked without another write.",
                              )
                            }
                          >
                            Reconcile acknowledgement ↗
                          </button>
                        )}
                        {selected.receipt && (
                          <details>
                            <summary>Verified destination receipt</summary>
                            <pre>
                              {JSON.stringify(selected.receipt, null, 2)}
                            </pre>
                          </details>
                        )}
                        <p className="detail-foot">
                          Observation {when(selected.updated)} UTC
                          <br />A conflict review is bound to the displayed
                          source version and exact destination fingerprint.
                        </p>
                      </aside>
                    )}
                  </div>
                </section>
                <section className="bottom-grid">
                  <div className="note-card">
                    <span className="note-symbol">↻</span>
                    <div>
                      <h3>A retry is a decision.</h3>
                      <p>
                        A refused request can be retried. A missing
                        acknowledgement is reconciled first. Independent CRM
                        edits are compared before replacement.
                      </p>
                      <button
                        className="text-button"
                        disabled={readOnly || busy}
                        onClick={() => setRehearsal(true)}
                      >
                        Open failure rehearsal ↗
                      </button>
                    </div>
                  </div>
                  <div className="export-card">
                    <span className="eyebrow">THE OBSERVED RECONCILIATION</span>
                    <h3>Take the trail with you.</h3>
                    <p>
                      Version outcomes, exact receipts and review notes. Exports
                      can contain private business fields.
                    </p>
                    <div className="export-links">
                      <a
                        href={
                          readOnly
                            ? "./evidence/reconciliation.json"
                            : "/api/export.json"
                        }
                        download
                      >
                        JSON report ↓
                      </a>
                      <a
                        href={
                          readOnly
                            ? "./evidence/reconciliation.csv"
                            : "/api/export.csv"
                        }
                        download
                      >
                        CSV ledger ↓
                      </a>
                    </div>
                  </div>
                </section>
              </>
            )}
            {view === "Connected records" && (
              <>
                <div className="section-top">
                  <div>
                    <p className="eyebrow">TWO INDEPENDENT RECORD SETS</p>
                    <h2>Inspect the real values.</h2>
                  </div>
                  <div className="actions">
                    <button
                      disabled={readOnly || busy}
                      onClick={() => newRecord("customer")}
                    >
                      New customer ＋
                    </button>
                    <button
                      disabled={readOnly || busy}
                      onClick={() => newRecord("order")}
                    >
                      New order ＋
                    </button>
                  </div>
                </div>
                <div className="systems-grid">
                  {(["source", "crm"] as const).map((role) => (
                    <section className="system-panel" key={role}>
                      <div className="system-panel-title">
                        <span className="system-icon">
                          {role === "source" ? "S" : "C"}
                        </span>
                        <div>
                          <h3>
                            {role === "source"
                              ? "Source application"
                              : "Owned reference CRM"}
                          </h3>
                          <p>
                            {role === "source"
                              ? "Versioned customers and orders"
                              : "Stable external IDs, conditional writes"}
                          </p>
                        </div>
                        <span
                          className={`status ${systems[role].ready ? "delivered" : "retry"}`}
                        >
                          {systems[role].ready ? "Available" : "Unavailable"}
                        </span>
                      </div>
                      {systems[role].records.map((record) => (
                        <div
                          className="system-record"
                          key={record.kind + record.id}
                        >
                          <div>
                            <span className="record-kind">
                              {record.kind} · v{record.version}
                            </span>
                            <h4>{display(record)}</h4>
                            <code>{record.id}</code>
                          </div>
                          <dl>
                            {Object.entries(record.payload).map(
                              ([key, value]) => (
                                <div key={key}>
                                  <dt>{key}</dt>
                                  <dd>{String(value)}</dd>
                                </div>
                              ),
                            )}
                          </dl>
                          <button
                            className="text-button"
                            disabled={readOnly || busy}
                            aria-label={`Edit ${role} ${record.id}`}
                            onClick={() => {
                              if (role === "source")
                                setEditor({
                                  kind: record.kind,
                                  id: record.id,
                                  version: record.version,
                                  payload: { ...record.payload },
                                  fresh: false,
                                });
                              else {
                                setCrmEditor(record);
                                setCrmValue(
                                  String(
                                    record.payload.displayName ??
                                      record.payload.reference,
                                  ),
                                );
                              }
                            }}
                          >
                            {role === "source"
                              ? "Edit source version"
                              : "Make independent CRM edit"}{" "}
                            ↗
                          </button>
                        </div>
                      ))}
                      {!systems[role].records.length && (
                        <div className="empty">
                          <p>
                            {systems[role].error ??
                              "No records yet. The destination starts empty."}
                          </p>
                        </div>
                      )}
                    </section>
                  ))}
                </div>
              </>
            )}
            {view === "Journal" && (
              <section className="journal">
                <div className="section-top">
                  <div>
                    <p className="eyebrow">THE LAST 400 EVENTS</p>
                    <h2>What actually happened.</h2>
                  </div>
                  <span>{state.journal.length} entries shown</span>
                </div>
                {state.journal.map((entry) => (
                  <article key={entry.id}>
                    <span className="journal-time">{when(entry.at)} UTC</span>
                    <div className="journal-dot" />
                    <div>
                      <span className="record-kind">EVENT {entry.seq}</span>
                      <h3>{label(entry.event)}</h3>
                      <p>{entry.detail}</p>
                    </div>
                  </article>
                ))}
                {!state.journal.length && (
                  <div className="empty">
                    <p>Capture changes to start the journal.</p>
                  </div>
                )}
              </section>
            )}
          </>
        )}
        <section className="scope-note">
          <span>↳</span>
          <p>
            <strong>
              A complete local reference workflow, with a defined boundary.
            </strong>{" "}
            One-way, fixed customer/order mappings; newest 1,000 captured
            events. The two reference applications are original code. No
            HubSpot, Salesforce or client account connection is claimed. Receipt
            history is not proof that a destination stayed unchanged.
          </p>
          <a href="https://github.com/SemmAlexx/crosswalk/blob/main/docs/CONTRACT.md">
            Read the contract ↗
          </a>
        </section>
      </main>
      <footer>
        <span>CROSSWALK / 1.0</span>
        <span>
          Original synthetic records ·{" "}
          {readOnly ? "Actual HTTP evidence" : "Local operator"}
        </span>
        <a href="https://github.com/SemmAlexx/crosswalk">
          Source & verification ↗
        </a>
      </footer>
      {editor && (
        <div className="modal-shade">
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="source-title"
            className="dialog"
          >
            <div className="detail-heading">
              <p className="eyebrow">SOURCE APPLICATION</p>
              <button
                aria-label="Close source editor"
                className="icon-button"
                onClick={() => setEditor(null)}
              >
                ×
              </button>
            </div>
            <h2 id="source-title">
              {editor.fresh ? "Add a " + editor.kind : "New source version"}
            </h2>
            <p>
              Save the source first, then capture and deliver its new version.
            </p>
            <form onSubmit={saveSource}>
              <label>
                External ID
                <input
                  aria-label="External ID"
                  required
                  pattern="[A-Za-z0-9_-]{1,48}"
                  disabled={!editor.fresh || busy}
                  value={editor.id}
                  onChange={(e) => setEditor({ ...editor, id: e.target.value })}
                />
              </label>
              {columns[editor.kind].map((c) => (
                <label key={c.source}>
                  {c.label.replace(" → minor units", "")}
                  <input
                    aria-label={c.label.replace(" → minor units", "")}
                    required
                    maxLength={c.source === "email" ? 160 : 120}
                    value={String(editor.payload[c.source] ?? "")}
                    onChange={(e) =>
                      setEditor({
                        ...editor,
                        payload: {
                          ...editor.payload,
                          [c.source]: e.target.value,
                        },
                      })
                    }
                  />
                </label>
              ))}
              <button className="primary full" disabled={busy}>
                Save source version
              </button>
            </form>
          </section>
        </div>
      )}
      {crmEditor && (
        <div className="modal-shade">
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="crm-title"
            className="dialog"
          >
            <div className="detail-heading">
              <p className="eyebrow">INDEPENDENT DESTINATION EDIT</p>
              <button
                className="icon-button"
                aria-label="Close CRM editor"
                onClick={() => setCrmEditor(null)}
              >
                ×
              </button>
            </div>
            <h2 id="crm-title">A manager changed a value.</h2>
            <p>
              This changes the actual owned CRM record and its fingerprint. A
              later source update will require a comparison.
            </p>
            <form onSubmit={saveCrm}>
              <label>
                CRM display value
                <input
                  aria-label="CRM display value"
                  required
                  maxLength={64}
                  value={crmValue}
                  onChange={(e) => setCrmValue(e.target.value)}
                />
              </label>
              <button className="primary full" disabled={busy}>
                Save CRM edit
              </button>
            </form>
          </section>
        </div>
      )}
      {rehearsal && (
        <div className="modal-shade">
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="rehearsal-title"
            className="dialog"
          >
            <div className="detail-heading">
              <p className="eyebrow">OWNED CRM / FAILURE REHEARSAL</p>
              <button
                className="icon-button"
                aria-label="Close rehearsal"
                onClick={() => setRehearsal(false)}
              >
                ×
              </button>
            </div>
            <h2 id="rehearsal-title">Trust the difficult path.</h2>
            <p>
              Configure an actual HTTP outcome in the independent reference
              service. These are deliberate test conditions, labelled in the
              journal.
            </p>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (
                  await command(
                    "/api/rehearsal",
                    { fault },
                    "Reference CRM failure condition updated. Deliver a pending record to observe the actual outcome.",
                  )
                )
                  setRehearsal(false);
              }}
            >
              <label>
                CRM condition
                <select
                  aria-label="CRM condition"
                  value={fault}
                  onChange={(e) => setFault(e.target.value)}
                >
                  <option value="none">
                    Healthy — return committed receipt
                  </option>
                  <option value="unavailable">
                    Unavailable — refuse before commit (503)
                  </option>
                  <option value="lost_ack">
                    Next write commits, acknowledgement lost (504)
                  </option>
                </select>
              </label>
              <button className="primary full" disabled={busy}>
                Set rehearsal condition
              </button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
