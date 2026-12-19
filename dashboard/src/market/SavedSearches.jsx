import { useEffect, useMemo, useState } from "react";
import { fmtDate } from "./data.js";
import { changes, criteria, label, readSaved, savedLimit, searchKey, snapshot } from "./watch.js";

function load() {
  try {
    const raw = localStorage.getItem(searchKey);
    return { records: readSaved(raw), raw };
  } catch {
    return { records: [], failed: true };
  }
}

export function useSearchHistory({ source, role, filters, result, ready, asOf }) {
  const [history, setHistory] = useState(load);
  const [status, setStatus] = useState("");
  const [changedOnly, setChangedOnly] = useState(false);
  const { records } = history;
  const query = criteria(source, role, filters);
  const match = query && records.find((r) => JSON.stringify(query) === JSON.stringify(criteria(r.source, r.role, r.filters)));
  const eligible = query && ready && asOf;
  const diff = useMemo(() => match && eligible ? changes(match, snapshot(result)) : null, [match, eligible, result]);
  const canFilter = !!diff?.badges.size;
  const filtered = canFilter && changedOnly;
  const visible = filtered ? result.filter((item) => diff.badges.has(item.row.key)) : result;
  useEffect(() => {
    function sync(e) {
      if (e.key && e.key !== searchKey) return;
      setHistory(load());
      setChangedOnly(false);
      setStatus("Saved searches changed in another tab.");
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  useEffect(() => { setChangedOnly(false); }, [match, canFilter]);
  function commit(next, note) {
    try {
      if (localStorage.getItem(searchKey) !== history.raw) {
        setHistory(load());
        setStatus("Saved searches changed in another tab. Review the list and try again.");
        return;
      }
      const raw = next.length ? JSON.stringify(next) : null;
      const records = readSaved(raw);
      if (raw) localStorage.setItem(searchKey, raw);
      else localStorage.removeItem(searchKey);
      setHistory({ records, raw });
      setStatus(note);
      setChangedOnly(false);
    } catch { setStatus("Couldn’t save changes. Check your browser storage and retry."); }
  }
  function save() {
    if (!eligible || (!match && records.length >= savedLimit)) return;
    const entry = { ...query, id: match?.id || crypto.randomUUID(), at: Date.now(), asOf, rows: snapshot(result) };
    commit([entry, ...records.filter((r) => r.id !== match?.id)], match ?
      "Comparison updated. The current results are your new starting point." : "Search saved on this browser.");
  }
  function remove(id) {
    commit(records.filter((r) => r.id !== id), "Search removed from this browser.");
  }
  return { match, ready: !!eligible, remove, save, records, failed: history.failed, status, setStatus,
    diff, visible, filtered, setChangedOnly, asOf, query };
}

const stamp = (t) => new Date(t).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });

export default function SavedSearches({ history, run, incomplete }) {
  const { ready, query, records, failed, status, setStatus, match, diff, filtered, setChangedOnly, asOf } = history;
  const [pending, setPending] = useState(null);
  return <>
    <details className="mk-saved" onToggle={() => { setPending(null); setStatus(""); }}>
      <summary>Saved searches{records.length > 0 && " (" + records.length + ")"}</summary>
      <p className="muted small">Recheck a search to see what changed. Anyone using this browser can see saved filters, public IDs and dates.
        CSV rows and contacts stay out of saved searches. Checks run when you ask.</p>
      {failed ? <p role="alert">Saved searches are unavailable in this browser. Search and shortlisting still work.</p> :
        !query ? <p className="small">Choose a public source and remove file contact filters to save a search.</p> :
        incomplete ? <p className="small">Hiring comparisons use the first page only. Recheck a saved search or choose a fresh role.</p> :
        !ready ? <p className="small">Wait for current results before saving. Earlier results are kept if a check fails.</p> :
        !match && records.length >= savedLimit ? <p>Remove a search to save another. You can keep up to {savedLimit}.</p> :
        !match && <div className="mk-line mk-save-action">
          <strong>{label(query)}</strong>
          <button className="btn small" onClick={history.save}>Save this search</button>
        </div>}
      {status && <p role="status">{status}</p>}
      {records.map((entry) => <div className="mk-line mk-saved-item" key={entry.id}>
        <div><strong>{label(entry)}</strong>
          <p className="small muted">{entry.rows.length.toLocaleString("en-US")} matched · saved {stamp(entry.at)}
            {" · "}{entry.source === "hiring" ? "first page checked " + stamp(entry.asOf) : "snapshot " + fmtDate(entry.asOf)}</p>
        </div>
        <div className="mk-actions">
          {pending === entry.id ? <>
            <button className="btn small" onClick={() => { history.remove(entry.id); setPending(null); }}>Confirm removal</button>
            <button className="mk-text" onClick={() => setPending(null)}>Cancel</button>
          </> : <>
            <button className="btn small" onClick={() => { setPending(null); setStatus(""); run(entry); }}>Recheck</button>
            <button className="mk-text" onClick={() => setPending(entry.id)}>Remove</button>
          </>}
        </div>
      </div>)}
    </details>
    {diff && <section className="mk-delta" aria-label="Changes since last review">
      <div className="mk-line">
        <strong role="status">{diff.added} new · {diff.updated} updated · {diff.absent} no longer shown</strong>
        <div className="mk-actions">
          {diff.badges.size > 0 && <button className="btn small" aria-pressed={filtered}
            onClick={() => setChangedOnly(!filtered)}>{filtered ? "Show all matches" : "Show changes only"}</button>}
          {(diff.badges.size > 0 || diff.absent > 0 || asOf !== match.asOf) && (pending === "update" ? <>
            <button className="btn small" onClick={() => { history.save(); setPending(null); }}>Use current results</button>
            <button className="mk-text" onClick={() => setPending(null)}>Cancel</button>
          </> : <button className="mk-text" onClick={() => setPending("update")}>Update comparison</button>)}
        </div>
      </div>
      <p className="small muted">Compared with {stamp(match.at)}. {match.source === "hiring" ?
        "Only the first page is compared. Listings can move off the page or expire. Updated means a newer listing date." :
        "Matches can change with the date or the published snapshot."}
        {match.source === "cordis" && " Updated means another project now matches."}
        {pending === "update" && " The current full result will replace your earlier comparison."}</p>
    </section>}
  </>;
}
