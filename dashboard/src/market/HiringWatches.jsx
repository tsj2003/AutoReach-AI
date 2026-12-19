import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client.js";
import { initialFilter, jobs, search } from "./data.js";
import { roles } from "./watch.js";

const path = "/api/market/watches";
const checkedAt = seconds => new Date(seconds * 1000).toLocaleString("en-GB", {
  dateStyle: "medium", timeStyle: "short",
});

function Watch({ watch, change, busy, manage, Card, selectedIds, onToggle, sheet, now }) {
  const [limit, setLimit] = useState(5);
  const [confirm, setConfirm] = useState("");
  const { role, changes, checked, ready, retrying, delayed, truncated } = watch;
  const result = useMemo(() => search(jobs(changes), initialFilter, now, sheet).result, [changes, now, sheet]);
  const labels = new Map(changes.map(i => [i.url, i.reason]));
  const ask = action => {
    if (confirm !== action) return setConfirm(action);
    setConfirm(""); change(action, watch);
  };
  useEffect(() => { setConfirm(""); setLimit(5); }, [watch.revision]);
  return <section aria-label={role + " watch"} className="mk-watch">
    <div className="mk-line">
      <div>
        <h3>{role}</h3>
        <p className="muted small">{ready ? "Last good check · " + checkedAt(checked) :
          "Waiting for the first successful check."}</p>
      </div>
      {manage && <div className="mk-actions">
        {(result.length > 0 || truncated) && <button className="btn small" disabled={busy}
          onClick={() => ask("review")}>{confirm === "review" ? "Confirm review for everyone" : "Mark all reviewed"}</button>}
        <button className="mk-text" disabled={busy} onClick={() => ask("stop")}>
          {confirm === "stop" ? "Confirm stop for everyone" : "Stop watch"}
        </button>
        {confirm && <button className="mk-text" onClick={() => setConfirm("")}>Cancel</button>}
      </div>}
    </div>
    {(delayed || retrying) && <p className="notice">Check delayed. Earlier results are preserved. Verify each listing on Himalayas.</p>}
    {truncated && <p className="notice">Some earlier changes no longer fit in this history. Review the current roles directly.</p>}
    {ready && (result.length ? <details>
      <summary>{result.length} {result.length === 1 ? "company" : "companies"} with unreviewed listings</summary>
      {result.slice(0, limit).map(company => <Card key={company.id} badge={labels.get(company.row.url)}
        selected={selectedIds.has(company.id)} disabled={selectedIds.size >= 50} {...{ company, onToggle, sheet, now }} />)}
      {result.length > limit && <button className="btn" onClick={() => setLimit(limit + 10)}>Show more changes</button>}
    </details> : <p className="small">No unreviewed listings within the expiry window.</p>)}
  </section>;
}

export default function HiringWatches({ active, preferredRole, ...props }) {
  const [role, setRole] = useState(preferredRole);
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [open, setOpen] = useState(false);
  const version = useRef(0);
  const posting = useRef(false);
  useEffect(() => { setRole(preferredRole); }, [preferredRole]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    function read() {
      if (posting.current || document.hidden) return;
      const n = ++version.current;
      api.get(path, { signal: controller.signal }).then(value => {
        if (!controller.signal.aborted && version.current === n) { setData(value); setError(""); }
      }).catch(e => {
        if (!controller.signal.aborted && version.current === n) setError(e.message || "Watches unavailable.");
      });
    }
    read();
    document.addEventListener("visibilitychange", read);
    const timer = setInterval(read, open ? 60000 : 300000);
    return () => {
      clearInterval(timer); controller.abort(); document.removeEventListener("visibilitychange", read);
    };
  }, [active, refresh, open]);

  async function change(action, watch) {
    if (posting.current) return;
    ++version.current; posting.current = true;
    setBusy(true); setError("");
    try {
      setData(await api.post(path, watch ? {
        role: watch.role, generation: watch.generation, revision: watch.revision, action,
      } : { role, action }));
    } catch (e) { setError(e.message || "Couldn’t change this watch. Refresh and try again."); }
    finally { posting.current = false; setBusy(false); }
  }

  const watches = data?.watches ?? [];
  const pending = watches.filter(w => w.truncated || w.changes.some(i => i.expires * 1000 > props.now));
  return <details className="mk-saved" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Hiring watches{watches.length > 0 && " (" + watches.length + ")"}
      {pending.length > 0 && <span className="mk-badge">{pending.length} to review</span>}</summary>
    <p className="muted small">Watch the first page of up to 20 recent roles on{" "}
      <a href="https://himalayas.app/" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">Himalayas</a>.
      Checks run about hourly, even with this tab closed. The first check sets a baseline. This workspace shares the latest
      120 unexpired listings per role. A new listing may have appeared earlier elsewhere.</p>
    {data && !data.online && <p className="notice" role="status">No recent worker check. Watches can be saved but updates may be delayed.</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading workspace watches…</p>}
    <div className="mk-line">
      {data?.can_manage ? <div className="mk-actions">
        <select aria-label="Role to watch" value={role} onChange={e => setRole(e.target.value)}>
          {roles.map(name => <option key={name}>{name}</option>)}
        </select>
        <button className="btn small" disabled={busy || watches.some(w => w.role === role)}
          onClick={() => change("start")}>{watches.some(w => w.role === role) ? "Watching" : "Watch this role"}</button>
      </div> : data && <p>Workspace owners and admins manage these watches.</p>}
      <button className="mk-text" onClick={() => setRefresh(n => n + 1)} disabled={busy}>Refresh watches</button>
    </div>
    {open && watches.map(watch => <Watch key={watch.generation} manage={data.can_manage} {...{ watch, change, busy, ...props }} />)}
  </details>;
}
