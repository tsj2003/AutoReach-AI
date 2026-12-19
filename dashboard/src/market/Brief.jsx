import { useEffect, useState } from "react";
import { fmtDate, projects, search, technology } from "./data.js";
import { hiringOptions } from "./brief.js";

export function directoryData(source, data) {
  return { ...data, rows: source === "technology" ? technology(data) : projects(data) };
}

const abbreviations = { ai: "AI", b2b: "B2B", b2c: "B2C", iot: "IoT", ml: "ML", saas: "SaaS" };
const display = terms => terms.split(" ").map(s => Object.hasOwn(abbreviations, s) ? abbreviations[s] : s).join(" ");

function Check({ title, filters, rows, now, job, choose }) {
  const number = search(rows, filters, now).result.length;
  const description = [
    display(filters.terms) || (job ? "All roles on this page" : "Any topic"),
    filters.place ? (job ? "Role in " : "Country · ") + filters.place : job && "Any role location",
    filters.small && "SMEs", filters.window === "soon" ? "Starts in 90 days" : filters.window && "Past " + filters.window + " days",
    filters.min && filters.min + "–" + filters.max + " employees", filters.exclude && "Exclude " + filters.exclude,
  ].filter(Boolean).join(" · ");
  return <div className="mk-question">
    <div><strong>{title}</strong><p>{description}</p></div>
    <button className="btn small" onClick={choose}>
      {number ? "View " + number.toLocaleString("en-US") + (number === 1 ? " company" : " companies") : "Edit filters · 0 matches"}
    </button>
  </div>;
}

export default function Brief({ plan, index, setIndexes, jobs, remote, sheet, now, open, clear, file }) {
  const [retry, setRetry] = useState(0);
  const [failure, setFailure] = useState(false);
  const { source, company } = plan;
  useEffect(() => {
    if (index || source === "csv") return;
    const req = new AbortController();
    const timer = setTimeout(() => req.abort("timeout"), 15000);
    setFailure(false);
    fetch("/app/market/" + source + ".json", { signal: req.signal, cache: "no-cache" })
      .then(async res => {
        if (!res.ok) throw new Error("Unavailable");
        const data = directoryData(source, await res.json());
        if (!req.signal.aborted) setIndexes(previous => ({ ...previous, [source]: data }));
      })
      .catch(() => { if (!req.signal.aborted || req.signal.reason === "timeout") setFailure(true); })
      .finally(() => clearTimeout(timer));
    return () => { clearTimeout(timer); req.abort(); };
  }, [source, index, retry, setIndexes]);
  const sourceName = source === "technology" ? "Tech directory" : source === "cordis" ? "EU projects" : "My CSV";
  const records = source === "csv" ? sheet?.rows : index?.rows;
  return <section className="mk-brief mk-card" aria-labelledby="mk-brief-title">
    <div className="mk-line">
      <h2 id="mk-brief-title">Check companies and roles separately</h2>
      <button className="mk-text" onClick={clear}>Clear brief</button>
    </div>
    <p className="muted">“{plan.raw}”</p>
    <p>Check whether the same employer appears in both lists. The sources use different company IDs.
      {plan.firstHire && <strong> A job post cannot confirm a first hire.</strong>}</p>
    <div className="mk-checks">
      <section aria-label="Company criteria">
        <h3>{sourceName}</h3>
        {records ? <>
          <p className="muted small">{index ? "Snapshot " + fmtDate(index.archiveDate) : "Checked in this tab"}</p>
          <Check title="Company filters" filters={company} rows={records} now={now} choose={() => open(source, company)} />
        </> : source === "csv" ? <>
          <p>Checking {company.min}–{company.max} employees requires your own file with an employees column.</p>
          <button className="btn small" onClick={file}>Use my CSV</button>
        </> : failure ? <><p role="alert">The directory didn’t load.</p>
          <button className="btn small" onClick={() => setRetry(n => n + 1)}>Retry directory</button>
        </> : <p role="status">Opening the directory…</p>}
      </section>
      <section aria-label="Hiring criteria">
        <h3>Remote hiring</h3>
        {remote ? <>
          <p className="muted small">{plan.role} · first page · {jobs.filter(row => row.expires * 1000 > now).length} active listings</p>
          {hiringOptions(plan).map(({ title, filters }) =>
            <Check key={title} {...{ title, filters, now }} rows={jobs} job choose={() => open("hiring", filters)} />)}
        </> : <p className="muted">Counts require a loaded hiring page.</p>}
      </section>
    </div>
    <p className="muted small">Each count applies only to the filters shown. A role location can differ from the company country.
      {company.exclude && " Exclusions apply to visible fields in each source. Jobs have no company domain."}</p>
  </section>;
}
