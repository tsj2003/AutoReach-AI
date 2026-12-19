import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client.js";
import useResource from "../api/useResource.js";
import { bounds, folders, panelFile, providers, responseURL, shortDate } from "./panel.js";

function ReportLink({ slot }) {
  const [result, setResult] = useState("");
  const link = useRef(null);
  const url = responseURL(slot, window.location.origin);
  return <div className="ev-link">
    <input ref={link} aria-label={"Private report link " + slot.number} value={url} readOnly
      onFocus={event => event.target.select()} />
    <button className="btn small" onClick={async () => {
      try { await navigator.clipboard.writeText(url); setResult("Copied"); }
      catch { link.current?.focus(); link.current?.select(); setResult("Copy the selected link"); }
    }}>Copy link</button>
    {result && <span role="status">{result}</span>}
  </div>;
}

const categories = { ...folders, unreported: "No report" };

function Distribution({ row }) {
  const items = Object.keys(categories).filter(key => row[key] > 0);
  return <div className="ev-distribution">
    <div className="section-head"><h3>{row.provider ? providers[row.provider] : "Entire panel"}</h3>
      <strong>{row.reported} of {row.planned} reported</strong></div>
    <div className="ev-bar" aria-hidden="true">
      {items.map(key => <i data-kind={key} key={key} style={{flex: row[key]}} />)}
    </div>
    <ul className="ev-key">{items.map(key => <li key={key}>
      <i aria-hidden="true" data-kind={key} />{categories[key]} <b>{row[key]}</b></li>)}</ul>
    <p className="small">Any inbox · {row.inbox_min} confirmed by respondents · {bounds(row)} of planned slots
      {row.unreported > 0 && " depending on outstanding reports"}</p>
  </div>;
}

function Panel({ panel, refresh }) {
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const expiry = Date.parse(panel.expires_at);
  const [expired, setExpired] = useState(() => expiry <= Date.now());
  useEffect(() => {
    if (!panel.open || expired) return;
    const timer = setTimeout(() => setExpired(true), Math.max(0, expiry - Date.now()));
    return () => clearTimeout(timer);
  }, [expiry, expired, panel.open]);
  const closed = !panel.open || expired;
  async function close() {
    setBusy(true); setError("");
    try {
      const data = await api.post("/api/evidence/panels/" + panel.id + "/close", {});
      if (data?.closed !== true) throw new Error("Closure unconfirmed. Refresh the panel.");
      setConfirm(false); refresh();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <article className="card ev-panel">
    <div className="section-head">
      <div><h2>{panel.label}</h2>
        <span className="muted small">{closed ? "Closed " : "Closes "}{shortDate(panel.closed_at || panel.expires_at)}</span></div>
      <div className="actions">
        <a className="btn small" download={panel.label + "-placement.csv"}
          href={"data:text/csv;charset=utf-8," + encodeURIComponent(panelFile(panel))}>Download results</a>
        {!closed && <button className="btn small" onClick={() => setConfirm(!confirm)}>{confirm ? "Keep open" : "Close panel"}</button>}
      </div>
    </div>
    {!closed && confirm && <div className="notice">
      <p>Closing a panel permanently stops new reports. Unused slots will still appear in the results.</p>
      <button className="btn" disabled={busy} onClick={close}>Confirm close</button>
    </div>}
    {error && <p role="alert" className="error">{error}</p>}
    <Distribution row={panel.totals} />
    {panel.providers.length > 1 && <div className="ev-columns">{panel.providers.map(row =>
      <Distribution key={row.provider} row={row} />)}</div>}
    <details>
      <summary>{closed ? "Review responses" : "Get private report links and review responses"}</summary>
      {!closed && <p className="small muted">Share each link privately with one consenting tester through a separate channel.
        Anyone holding the link can file its single response. Attainly won’t send the test message or the link.</p>}
      <ol className="ev-slots">{panel.slots.map(slot => <li key={slot.number}>
        <span>#{slot.number} · {providers[slot.provider]}</span>
        {slot.folder ? <span>{folders[slot.folder]} · {shortDate(slot.reported_at)}</span> :
          !closed && slot.link ? <ReportLink slot={slot} /> : <span>No report</span>}
      </li>)}</ol>
    </details>
  </article>;
}

function NewPanel({ created }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [counts, setCounts] = useState({});
  const total = Object.values(counts).reduce((a, b) => a + Number(b), 0);
  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const label = new FormData(event.currentTarget).get("label").trim();
    setBusy(true); setError("");
    try {
      const result = await api.post("/api/evidence/panels", {
        label, counts: Object.fromEntries(Object.entries(counts).map(([k,v]) => [k, Number(v)])), consent: true,
      });
      if (!result?.id) throw new Error("Refresh before retrying with the same reference.");
      created(result.id);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <form onSubmit={submit} className="card ev-form">
    <h2>Plan a placement check</h2>
    <p>Use one sender, one message and a fixed observation window. Plan one slot per distinct consenting inbox before the test.
      Keep the address list and test copy outside Attainly. The counts lock when you create the panel.</p>
    <label>Panel reference
      <input name="label" required minLength={3} maxLength={30} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]{2,29}"
        placeholder="team-a-v1" autoComplete="off" />
      <span className="muted small">Use a short code with letters, numbers, underscores or hyphens. No names or email addresses.</span>
    </label>
    <fieldset><legend>Mailboxes by provider</legend>
      <div className="ev-counts">
        {Object.entries(providers).map(([key, label]) => <label key={key}>{label}
          <input type="number" inputMode="numeric" min={0} max={50} step={1}
            value={counts[key] ?? ""} onChange={e => setCounts({ ...counts, [key]: e.target.value })} placeholder="0" />
        </label>)}
      </div>
    </fieldset>
    <label className="ev-choice"><input type="checkbox" required />
      Every participant agreed to the test. I’ll assign a separate slot to each inbox.</label>
    <p className="small muted" role="status">{total} of 50 slots · Report links expire in seven days. Creating a panel sends nothing.</p>
    {error && <p role="alert" className="error">{error}</p>}
    <button className="btn primary" disabled={busy || total < 1 || total > 50}>{busy ? "Creating…" : "Create panel"}</button>
  </form>;
}

export default function Placement() {
  const { data, loading, error, refresh } = useResource("/api/evidence/panels");
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState("");
  const panels = data?.panels || [];
  const panel = panels.find(p => p.id === selected) || panels[0];
  return <section aria-label="Placement panels" className="ev-section">
    <div className="section-head">
      <div><h2>Recipient-reported placement</h2>
        <p className="muted">Test one message with people who agreed to check their inboxes.</p></div>
      <div className="actions">
        <button className="btn" disabled={loading} onClick={refresh}>Refresh reports</button>
        <button className="btn primary" onClick={() => setCreating(!creating)}>{creating ? "Cancel" : "New panel"}</button>
      </div>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {creating && <NewPanel created={id => { setSelected(id); setCreating(false); refresh(); }} />}
    {!creating && panel && <>
      {panels.length > 1 && <label>View panel
        <select value={panel.id} onChange={event => setSelected(event.target.value)}>
          {panels.map(p => <option key={p.id} value={p.id}>{p.label} · {p.totals.reported}/{p.totals.planned} reported</option>)}
        </select></label>}
      <Panel key={panel.id} panel={panel} refresh={refresh} />
    </>}
    {!creating && !panel && !loading && !error && <div className="card">
      <h3>No placement panel yet</h3>
      <p>Start with a fixed set of independent mailboxes across the providers your customers use. One report per link
        lets you keep missing responses in view.</p>
    </div>}
    <details className="card ev-notes"><summary>How to read a placement check</summary>
      <p>Main inbox and other inbox tabs count toward any inbox. The lower bound treats every unreported slot as outside the inbox.
        The upper bound treats every unreported slot as inside. Reports of a missing message stay separate from spam.</p>
      <p>These are self-reports. Attainly cannot verify independent ownership, whether every test was sent, or whether a
        participant moved a message. A panel describes this run only. It cannot establish a commercial inbox rate.
        Your own <Link to="/operations/mailboxes">mailbox test</Link> stays separate.</p>
    </details>
  </section>;
}
