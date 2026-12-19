import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import SavedSearches, { useSearchHistory } from "./SavedSearches.jsx";
import BusinessBrief from "./BusinessBrief.jsx";
import HiringWatches from "./HiringWatches.jsx";
import { related, topicIndex } from "./recommend.js";
import { roles } from "./watch.js";
import Brief, { directoryData } from "./Brief.jsx";
import { hiringBrief, roleFor, wantsJobs } from "./brief.js";
import { columns, compareSegments, day, fmtDate, idOf, initialFilter, interpret, jobs, matchesFor, readSheet, roleLabels, search, technologyFilters } from "./data.js";

const sources = { technology: "Tech", cordis: "EU projects", hiring: "Hiring", csv: "My CSV" };
const examples = {
  technology: ["SaaS in the US", "Fintech in India", "AI companies in Germany", "SaaS CEOs", "SaaS in the US hiring sales"],
  cordis: ["AI companies in Germany", "Upcoming projects", "Renewable energy SMEs in Spain"],
  hiring: ["Sales", "Marketing", "Software engineer"],
};
const format = (n) => n.toLocaleString("en-US");
const fileLimit = 4 * 1024 * 1024;

export function External({ url, children }) {
  return <a className="mk-external" href={url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
    {children}<svg aria-hidden="true" width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M4 16 16 4M5 4h11v11" /></svg>
  </a>;
}

function FilePanel({ sheet, load, clear, count }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef(null);
  async function choose(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setError("");
    setBusy(true);
    event.target.value = "";
    try {
      if (!file.size || file.size > fileLimit) throw new Error("Choose a non-empty CSV up to 4 MiB.");
      let text;
      try { text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
      catch { throw new Error("Couldn’t read this file. Save it as a UTF-8 CSV."); }
      const data = readSheet(text);
      load({ ...data, file: file.name });
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="mk-file" aria-busy={busy}>
    {sheet ? <>
      <div className="mk-line"><strong>{sheet.file}</strong>
        <button className="btn small" disabled={count > 0} onClick={clear}>Remove file</button></div>
      <p className="muted small" role="status">{format(sheet.rows.length)} rows · {format(sheet.companies)} companies · {sheet.stops.size} opted-out addresses.
        {" "}Review suggested contacts on your shortlist. {count > 0 && "Clear the shortlist before replacing this file."}</p>
    </> : <>
      <div className="mk-line">
        <div><strong>Search a client list or match known contacts</strong>
          <p className="muted small">Read in this tab. Only companies and contacts you choose to save go to your workspace.</p></div>
        <input ref={input} type="file" hidden accept=".csv,text/csv" aria-label="Company CSV" onChange={choose} />
        <div className="mk-actions">
          <a className="btn" href={"data:text/csv;charset=utf-8," + encodeURIComponent(columns + "\r\n")}
            download="attainly-companies.csv">Get template</a>
          <button className="btn primary" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Reading…" : "Choose CSV"}</button>
        </div>
      </div>
      <details><summary>CSV columns and matching rules</summary>
        <p>Use UTF-8 with a header, up to 10,000 rows or 4 MiB. Only <code>company</code> is required. Supported columns are</p>
        <p><code>{columns.replaceAll(",", ", ")}</code></p>
        <p>Use YYYY-MM-DD for dates. Include all known opt-outs. If the unsubscribed column is present, mark every address yes or no. A yes on any row holds that address throughout this file.</p>
        <p>Rows group by supplied domain, otherwise by exact company name. Contact suggestions require a matching domain or an unambiguous name. Always check the person and their permission yourself.</p>
      </details>
    </>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

function Leadership({ row, role }) {
  if (!row.leaders?.length) return null;
  const people = row.leaders.filter(p => !role || role === "any" || p.roles.includes(role));
  return <details className="mk-leadership" key={role} open={Boolean(role)}>
    <summary>{people.length} {people.length === 1 ? "person" : "people"} listed · {roleLabels[role] || "Public roles"}</summary>
    <p className="small muted">Wikidata statements with references · {fmtDate(row.rolesAsOf)}.
      Roles may be historical. Verify who works here and get permission before contacting anyone.</p>
    <ul>{people.map(p => <li key={p.id}>
      <External url={"https://www.wikidata.org/wiki/" + p.id}>{p.name}</External>
      <span>{p.roles.map(prop => <External key={prop} url={row.url + "#" + prop}>{roleLabels[prop]} source</External>)}</span>
    </li>)}</ul>
  </details>;
}

export function Evidence({ row, now = Date.now(), role }) {
  if (row.source === "technology") return <><div className="mk-proof">
    <div><strong>{row.title}</strong></div>
    <span>Directory match · no timing signal</span>
    <External url={row.url}>Wikidata</External>
  </div><Leadership row={row} role={role} /></>;
  if (row.source === "cordis") return <div className="mk-proof">
    <div><strong>{row.title}</strong> · {row.role === "coordinator" ? "Project coordinator" : "Project participant"}</div>
    <span>EC signed {fmtDate(row.date)} · {row.start > day(now) ? "Starts " : "Scheduled start "}{fmtDate(row.start)}</span>
    <External url={row.url}>CORDIS project</External>
  </div>;
  if (row.source === "hiring") return <div className="mk-proof">
    <div><strong>{row.expires * 1000 > now ? row.title : "Listing expired. Recheck this company."}</strong></div>
    <span>Listing updated {fmtDate(row.date)}</span>
    <External url={row.url}>Himalayas</External>
  </div>;
  return <div className="mk-proof">
    <div><strong>{row.title || "Company record"}</strong>{row.description ? " · " + row.description : ""}</div>
    <span>CSV record {row.number}{row.date && " · " + fmtDate(row.date)}</span>
  </div>;
}

export function SignalCard({ company, selected, onToggle, sheet, now, disabled, badge, similar, leadership }) {
  const { row, evidence, segment } = company;
  const fileContacts = matchesFor(sheet, row);
  const [limit, setLimit] = useState(4);
  const places = row.locations.slice(0, 3).join(", ") + (row.locations.length > 3 ? " +" + (row.locations.length - 3) : "");
  return <article className="mk-company" data-selected={selected}>
    <div className="mk-company-head">
      <div>
        {badge && <span className="mk-badge">{badge}</span>}
        <h3>{row.name}</h3>
        <div className="mk-meta">{row.domain && <span>{row.domain}</span>}
          {places && <span>{row.source === "hiring" && "Role in "}{places}</span>}
          {row.small && <span>SME</span>}{row.size && <span>{format(row.size)} employees</span>}
          {fileContacts.length > 0 && <span>{fileContacts.length} in your file</span>}
        </div>
      </div>
      <button className="btn small" aria-pressed={selected} disabled={!selected && disabled}
        aria-label={(selected ? "Remove " : "Shortlist ") + row.name} onClick={() => onToggle(company)}>
        {selected ? "✓ Added" : "+ Add"}
      </button>
    </div>
    {company.reason && <div className="mk-reason">{company.reason}</div>}
    <Evidence row={row} now={now} role={leadership} />
    {!!row.topics.length && <div className="mk-tags">
      {[segment, ...row.topics.filter((t) => t !== segment)].slice(0, 4).map((tag) => <span key={tag}>{tag}</span>)}
    </div>}
    {evidence.length > 1 && <details>
      <summary>{evidence.length - 1} more {row.source === "cordis" ? "project" : row.source === "csv" ? "row" : "listing"}{evidence.length > 2 && "s"}</summary>
      {evidence.slice(1, limit).map((r) => <Evidence key={r.url || r.number} row={r} now={now} />)}
      {limit < evidence.length && <button className="btn small" onClick={() => setLimit(limit + 8)}>Show more evidence</button>}
    </details>}
    {similar && row.topics.length > 0 && <button className="mk-text mk-similar" type="button"
      aria-label={"Find similar companies to " + row.name} onClick={() => similar(row)}>Find similar companies</button>}
  </article>;
}

function Comparison({ segments, known, sheet, active, pick }) {
  const [other, setOther] = useState("");
  const [open, setOpen] = useState(false);
  const first = active || segments[0];
  const options = segments.filter((s) => s !== first);
  const second = options.find((s) => s.label === other) || options[0];
  if (!second) return null;
  const { groups, total } = compareSegments(first, second, known);
  const choose = (label, value, choices, update) => <label>{label}
    <select value={value} onChange={(e) => update(e.target.value)}>
      {choices.map((s) => <option value={s.label} key={s.label}>{s.label} ({format(s.count)})</option>)}
    </select>
  </label>;
  return <details className="mk-compare" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Compare two segments</summary>
    {open && <>
    {choose("First segment", first.label, segments, pick)}
    {choose("Compare with", second.label, options, setOther)}
    <p><strong>{format(total)} unique companies</strong></p>
    <div className="mk-overlap" aria-hidden="true">{groups.map((g, i) =>
      <span style={{ width: (100 * g.count / total) + "%" }} key={i} />)}</div>
    {groups.map((g, i) => <div className="mk-pair" key={i}>
      <span>{g.name}</span><b>{format(g.count)}</b>
      {sheet && <small>{format(g.known)} with a possible CSV contact</small>}
    </div>)}
    <button className="btn small" onClick={() => { setOther(first.label); pick(second.label); }}>View second segment</button>
    <p className="muted small">{sheet ? "File opt-outs are excluded from possible contacts. Confirm permission separately." :
      "Load a CSV to check where you already know someone."}</p>
    </>}
  </details>;
}

function Segments({ segments, filters, refine, total, known, sheet }) {
  const [more, setMore] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const top = segments.slice(0, more ? 30 : 6);
  const active = segments.find((s) => s.label === filters.segment);
  if (active && !top.includes(active)) top.unshift(active);
  if (!segments.length) return null;
  return <aside className="mk-groups" aria-label="Explore segments">
    <button className="mk-text mk-segment-switch" aria-expanded={expanded} aria-controls="mk-segments"
      onClick={() => setExpanded(!expanded)}>{expanded ? "Hide segments" : "Explore segments"} ({segments.length})
      {filters.segment && " · " + filters.segment}</button>
    <div id="mk-segments" data-expanded={expanded}>
    <div className="mk-line"><h2>Segments</h2>
      <button className="mk-text" onClick={() => refine({ segment: "" })} disabled={!filters.segment}>All ({format(total)})</button>
    </div>
    <p className="muted small">Companies can appear in several topics. Pick one to narrow the list.</p>
    <Comparison {...{ segments, known, sheet, active }} pick={(segment) => refine({ segment })} />
    <div className="mk-bars">
      {top.map(({ label, count }) => <button key={label} title={label} aria-pressed={filters.segment === label}
        onClick={() => { refine({ segment: label === filters.segment ? "" : label }); setExpanded(false); }}>
        <span>{label}</span><b>{format(count)}</b>
        <span aria-hidden="true" className="mk-track"><i style={{ width: (100 * count / total) + "%" }} /></span>
      </button>)}
    </div>
    {segments.length > 6 && <button className="mk-text" onClick={() => setMore(!more)}>{more ? "Show fewer" : "More segments"}</button>}
    {segments.length > 30 && <label className="mk-topic">All {format(segments.length)} topics
      <select value={filters.segment} onChange={(e) => refine({ segment: e.target.value })}>
        <option value="">Any topic</option>
        {[...segments].sort((a, b) => a.label.localeCompare(b.label)).map((s) =>
          <option key={s.label} value={s.label}>{s.label} ({s.count})</option>)}
      </select></label>}
    {active && active.count < active.size && <div className="mk-neighbors">
      <strong>Expand this segment</strong>
      <p>Remove the keywords to see {format(active.size - active.count)} more companies in {active.label}.</p>
      <button className="btn small" onClick={() => { refine({ terms: "", segment: active.label }); setExpanded(false); }}>See all {format(active.size)}</button>
    </div>}
    </div>
  </aside>;
}

function Filters({ source, filters, refine, locations, sheet }) {
  const field = (key) => ({ value: filters[key], onChange: (e) => refine({ [key]: e.target.value }) });
  return <div className="mk-fields">
    <label>Keywords<input {...field("terms")} placeholder="All terms" maxLength={160} /></label>
    <label>{source === "hiring" ? "Role location" : "Country"}
      <select {...field("place")}><option value="">Any location</option>
        {locations.map((c) => <option key={c}>{c}</option>)}</select>
    </label>
    {source !== "technology" && <label>Timing<select {...field("window")}>
      <option value="">Any date</option>
      {source === "cordis" && <option value="soon">Starts in 90 days</option>}
      <option value="30">Past 30 days</option><option value="90">Past 90 days</option>
    </select></label>}
    <label>Exclude words<input {...field("exclude")} maxLength={120} placeholder="Any of these" /></label>
    {source === "technology" && <label>Listed leadership<select {...field("leadership")}>
      <option value="">All companies</option>
      {Object.entries(roleLabels).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
    </select></label>}
    {sheet && <label>File contacts<select {...field("coverage")}>
      <option value="">Any match</option><option value="known">Possible contact</option>
      <option value="held">Only opted out</option><option value="missing">No contact</option>
    </select></label>}
    {source === "cordis" && <label className="mk-check"><input type="checkbox" checked={filters.small}
      onChange={(e) => refine({ small: e.target.checked })} />SMEs only</label>}
    {source === "csv" && <>
      <label>Min. employees<input {...field("min")} max={99999999} min={1} type="number" /></label>
      <label>Max. employees<input {...field("max")} max={99999999} min={1} type="number" /></label>
    </>}
  </div>;
}

function sourceInfo(source, index, remote, sheet) {
  if (source === "technology" && index) return <details className="mk-info">
    <summary>Tech directory · snapshot {fmtDate(index.archiveDate)}</summary>
    <p>Selected companies labelled as software, tech or startups on Wikidata. These community-maintained country,
      domain and industry statements may be historical. Verify the business before making contact.</p>
    {index.leadership && <p>{format(Object.keys(index.leadership.claims).length)} companies have at least one
      referenced founder, CEO or chair statement. An empty record means no matching entry in this sample.</p>}
    <p>{index.credit} <External url={index.source}>Source and licence</External></p>
  </details>;
  if (source === "cordis" && index) return <details className="mk-info">
    <summary>EU Horizon projects · snapshot {fmtDate(index.archiveDate)}</summary>
    <p>Selected private businesses on signed projects. Topics describe projects, not each company’s industry.
      The date filter uses the European Commission signature. Upcoming projects use their scheduled start.
      An award does not prove purchasing plans.</p>
    <p>{index.credit} <External url={index.source}>Dataset</External> <External url={index.license}>CC BY 4.0</External></p>
  </details>;
  if (source === "hiring" && remote) return <p className="mk-info">
    <External url="https://himalayas.app/">Himalayas</External> · checked {new Date(remote.checked * 1000).toLocaleString("en-GB")}.
    {" "}Up to 3 pages per role. Locations apply to the job. Dates reflect listing updates. Check availability at the source.
  </p>;
  if (source === "csv" && sheet) return <p className="mk-info">Search company names, domains, industries, titles and signals in this file.
    Timing uses signal_date. No provider checks.</p>;
  return null;
}

export default function Discover({ selected, onToggle, sheet, setSheet, now, onRefresh, active, user, draft, setDraft }) {
  const { state } = useLocation();
  const fromReport = ["technology", "cordis"].includes(state?.directory) &&
    typeof state?.segment === "string" && state.segment.length <= 180;
  const [source, setSource] = useState(fromReport ? state.directory : "technology");
  const [filters, setFilters] = useState(fromReport ? { ...initialFilter, segment: state.segment } : initialFilter);
  const [open, setOpen] = useState(false);
  const [brief, setBrief] = useState("");
  const [pair, setPair] = useState(null);
  const [seed, setSeed] = useState(null);
  const resultsHeading = useRef(null);
  const planning = pair && !pair.opened;
  const [indexes, setIndexes] = useState({});
  const index = indexes[source];
  const [role, setRole] = useState(roles[0]);
  const [remote, setRemote] = useState(null);
  const [page, setPage] = useState(1);
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [limit, setLimit] = useState(12);
  const file = source === "csv";
  const hiring = source === "hiring";
  const tech = source === "technology";
  useEffect(() => {
    if (source === "csv" || index) {
      setError(""); setBusy(false);
      return;
    }
    const request = new AbortController();
    const path = source !== "hiring" ? "/app/market/" + source + ".json" :
      "/api/market/hiring?" + new URLSearchParams({ role, page });
    setBusy(true);
    setError("");
    const timer = setTimeout(() => request.abort("timeout"), 15000);
    fetch(path, { signal: request.signal, cache: "no-cache" }).then(async (res) => {
      if (!res.ok) throw new Error("unavailable");
      const data = await res.json();
      if (request.signal.aborted) return;
      if (source !== "hiring") {
        const directory = directoryData(source, data);
        setIndexes((prev) => ({ ...prev, [source]: directory }));
      }
      else {
        if (!Array.isArray(data.items)) throw new Error("invalid");
        setRemote((prev) => {
          const before = page > 1 && prev?.role === role ? prev.items : [];
          return { ...data, role, page, items: [...before, ...data.items],
            checked: before.length ? Math.min(prev.checked, data.checked) : data.checked,
            stale: data.stale || (before.length > 0 && prev.stale) };
        });
      }
    }).catch(() => {
      if (!request.signal.aborted || request.signal.reason === "timeout")
        setError(source !== "hiring" ? "The directory didn’t load. Retry or choose another source." :
          "Hiring data is temporarily unavailable. Retry later or choose another source.");
    }).finally(() => {
      clearTimeout(timer);
      if (!request.signal.aborted || request.signal.reason === "timeout") setBusy(false);
    });
    return () => { clearTimeout(timer); request.abort(); };
  }, [source, index, page, role, retry]);

  const rows = useMemo(() => file ? sheet?.rows || [] : hiring ?
    (remote?.role === role ? jobs(remote.items) : []) : index?.rows || [], [file, sheet, hiring, role, remote, index]);
  const locations = useMemo(() => [...new Set(rows.flatMap((r) => r.locations))].sort(), [rows]);
  const filtersUsed = useDeferredValue(filters);
  const { result, segments, total, records, known } = useMemo(
    () => search(rows, filtersUsed, now, sheet), [rows, filtersUsed, now, sheet]);
  const history = useSearchHistory({ source, role, filters, result,
    ready: !busy && !error && filters === filtersUsed && (hiring ? page === 1 && !remote?.stale : !!index),
    asOf: hiring ? remote?.checked * 1000 : Date.parse(index?.archiveDate) });
  const directory = tech || source === "cordis";
  const frequencies = useMemo(() => directory ? topicIndex(rows) : null, [rows, directory]);
  const compared = useMemo(() => seed && frequencies && related(seed, history.visible, frequencies),
    [seed, history.visible, frequencies]);
  const visible = compared ? compared.results : history.visible;
  function focusResults() {
    requestAnimationFrame(() => {
      resultsHeading.current?.focus({ preventScroll: true });
      resultsHeading.current?.scrollIntoView({ block: "start" });
    });
  }
  function similar(row) {
    setSeed(row); setLimit(12); focusResults();
  }
  function recheck(entry) {
    setSeed(null);
    onRefresh();
    setPair(null);
    setIndexes((previous) => ({ ...previous, [entry.source]: undefined }));
    setSource(entry.source); setFilters(entry.filters); setBrief(""); setLimit(12);
    setRemote(null); setPage(1); setRole(entry.role); setOpen(false);
    setError(""); setNotice(""); setBusy(true); setRetry((n) => n + 1);
  }
  const selectedIds = new Set(selected.map((item) => idOf(item.row)));
  const hasFilters = Object.keys(initialFilter).some((k) => filters[k] !== initialFilter[k] && k !== "order");
  const options = filters.place && !locations.includes(filters.place) ? [filters.place, ...locations] : locations;
  function reset() {
    setSeed(null);
    setPair(null); setBrief(""); setFilters(initialFilter); setOpen(false); setLimit(12); setNotice("");
  }
  function changeSource(next) {
    if (source === next) {
      if (planning) reset();
      return;
    }
    reset(); setSource(next); setError(""); setBusy(next !== "csv" && !indexes[next]);
    setPage(1); setRemote(null); setRole(roles[0]);
  }
  function refine(patch) {
    setNotice("");
    setLimit(12);
    setFilters((f) => ({ ...f, segment: "order" in patch ? f.segment : "", ...patch }));
    if (!("order" in patch) && (!("segment" in patch) || "terms" in patch)) setBrief("");
  }
  function chooseRole(value) {
    if (role === value) return;
    setRole(value); setPage(1); setRemote(null); setError(""); setBusy(true);
  }
  function compare(plan) {
    reset(); onRefresh();
    setPair({ ...plan, opened: false }); setBrief(plan.raw);
    setSource("hiring"); setRole(plan.role); setPage(1);
    setRemote(null); setError(""); setBusy(true); setRetry(n => n + 1);
  }
  function checkPart(next, nextFilters) {
    if (next !== source) changeSource(next);
    setPair({ ...pair, opened: true });
    setFilters(nextFilters); setBrief(""); setOpen(true); setLimit(12); setNotice("");
  }
  function apply(text) {
    setSeed(null);
    const mixed = hiringBrief(text, source, locations);
    if (mixed?.problem) return setNotice(mixed.problem);
    if (mixed) return compare(mixed);
    setPair(null);
    const useHiring = !file && (hiring || wantsJobs(text));
    let f = interpret(useHiring ? text.replace(/(?:^|[\s,;])(hiring|remote|roles?)(?=[\s,;:]|$)/gi, " ") : text,
      useHiring && !hiring ? [] : locations);
    if (tech && !useHiring) {
      try { f = technologyFilters(f); }
      catch (error) { setNotice(error.message); return; }
    }
    if ((!file && (f.min || f.max)) || ((file || tech || useHiring) && (f.small || f.window === "soon")) ||
        (tech && !useHiring && f.window)) {
      setNotice("Use the CSV for numeric team sizes. SME status and upcoming projects are available for EU projects only.");
      return;
    }
    if (!hiring && useHiring) changeSource("hiring");
    if (useHiring) {
      const requested = roleFor(f.terms);
      if (requested) chooseRole(requested);
    }
    setFilters(f); setBrief(text); setOpen(!window.matchMedia("(max-width: 760px)").matches); setLimit(12); setNotice("");
  }
  const count = selected.length;
  return <section hidden={!active} aria-label="Company search">
    <div className="mk-query">
      <div className="mk-tabs" role="group" aria-label="Company source">
        {Object.entries(sources).map(([key, label]) =>
          <button key={key} aria-pressed={key === source} onClick={() => changeSource(key)}>{label}</button>)}
      </div>
      {file && <FilePanel sheet={sheet} count={count} load={(data) => {
        setSheet(data);
        if (pair?.source === "csv" && pair.opened) checkPart("csv", pair.company);
        else reset();
      }}
        clear={() => { setSheet(null); reset(); }} />}
      {(!file || sheet) && <>
        <form className="mk-search" onSubmit={(event) => { event.preventDefault(); apply(brief); }}>
          {hiring && !planning && <select aria-label="Himalayas role" value={role} onChange={(e) => { reset(); chooseRole(e.target.value); }}>
            {roles.map((r) => <option key={r}>{r}</option>)}</select>}
          <input value={brief} onChange={(e) => setBrief(e.target.value)} maxLength={160}
            type="search" aria-label="Describe the companies" autoComplete="off"
            placeholder={file ? "Software firms in India with 10–50 employees" : hiring ? "e.g. Sales in the US" :
              tech ? "e.g. SaaS companies in the US" : "e.g. AI companies in Germany"} />
          <button className="btn primary">Search</button>
          {!planning && <button className="btn" type="button" aria-expanded={open} aria-controls="mk-refine"
            onClick={() => setOpen(!open)}>Filters{hasFilters && " •"}</button>}
        </form>
        {pair?.opened && <button className="mk-text" onClick={() => compare(pair)}>Back to both checks</button>}
        {!planning && !file && !open && !hasFilters && <div className="mk-suggest"><span>Try</span>
          {examples[source].map((q) => <button key={q} onClick={() => apply(q)}>{q}</button>)}
        </div>}
        {!open && hasFilters && <button className="mk-text mk-summary-filter" onClick={() => setOpen(true)}>
          {[filters.terms, filters.place, filters.small && "SME", filters.window === "soon" ? "Starts in 90 days" :
            filters.window && "Last " + filters.window + " days", filters.min && filters.min + "+ employees",
            filters.max && "Up to " + filters.max, filters.exclude && "Exclude " + filters.exclude,
            filters.coverage && "Contact filter", roleLabels[filters.leadership], filters.segment]
            .filter(Boolean).join(" · ")} · Edit
        </button>}
        {notice && <p className="notice" role="alert">{notice}</p>}
        <div id="mk-refine" hidden={!open}>
          <Filters source={source} filters={filters} refine={refine} locations={options} sheet={sheet} />
          <p className="small muted">Check the location and keywords above. All keywords must match one record. {tech || source === "cordis" ?
            "AI, ML, IoT, SaaS, fintech, B2B and B2C need a matching source topic. Enter a full domain to find a website." :
            "AI, ML, IoT, SaaS, fintech, B2B and B2C need support in the role, signal or industry."}</p>
        </div>
      </>}
    </div>
    <div className="mk-helpers">
      {sourceInfo(source, index, remote, sheet)}
      {user && !planning && <HiringWatches key={"watches-" + user.tenant_id} preferredRole={role} Card={SignalCard}
        {...{ selectedIds, onToggle, sheet, now, active }} />}
      {user && directory && !planning && <BusinessBrief key={user.tenant_id} {...{ rows, filters, sheet, now, draft, setDraft, source }}
        pick={query => { setPair(null); setSeed(null); refine(query); setBrief(query.terms); setOpen(true); focusResults(); }} />}
      {!planning && !seed && <SavedSearches history={history} run={recheck} incomplete={hiring && page > 1} />}
    </div>
    {error && <div className="error mk-line" role="alert">{error}<button className="btn small" onClick={() => setRetry(retry + 1)}>Retry</button></div>}
    {hiring && remote?.stale && <p className="notice" role="status">Showing an earlier check because the latest update failed. Recheck each listing.</p>}
    {busy && <p className="mk-loading" role="status">{hiring ? "Checking remote roles…" : "Opening company records…"}</p>}
    {planning && <Brief plan={pair} index={indexes[pair.source]} setIndexes={setIndexes} jobs={rows}
      remote={remote} sheet={sheet} now={now} open={checkPart} clear={reset} file={() => checkPart("csv", pair.company)} />}
    {!planning && (rows.length > 0 || (!error && !busy && !file)) && <div className="mk-results" aria-busy={filters !== filtersUsed}>
      <Segments {...{ segments, filters, refine, total, known, sheet }} />
      <section className="mk-list">
        {compared && <div className="mk-delta mk-comparison">
          <div className="mk-line"><strong>Similar to {seed.name}</strong>
            <button className="mk-text" onClick={() => similar(null)}>End comparison</button></div>
          <p className="small">Matching within these results. Rarer shared {tech ? "categories" : "project topics"} rank first.
            Country breaks ties. This measures similarity, not purchase intent.</p>
          {compared.broadOnly && <p className="small">Only broad categories overlap. Check each source before shortlisting.</p>}
          {!!(filters.terms || filters.segment) && <button className="mk-text" onClick={() => {
            refine({ terms: "", segment: "" }); setBrief(""); history.setChangedOnly(false);
          }}>Compare without keywords or segment</button>}
        </div>}
        <div className="mk-line">
          <div role="status">
            <h2 tabIndex={-1} ref={resultsHeading}>{format(visible.length)} {compared ? "similar " : ""}{visible.length === 1 ? "company" : "companies"}</h2>
            <span className="muted small">{history.filtered ? "Changed matches from " + format(result.length) + " companies" :
              tech ? "Wikidata directory" : format(records) + (file ? " CSV rows" : hiring ? " listings loaded" : " project links")}
              {filters.segment && " · " + filters.segment}</span>
          </div>
          <div className="mk-actions">
            {hasFilters && <button className="mk-text" onClick={reset}>Clear filters</button>}
            {!tech && !compared && <select aria-label="Sort companies" value={filters.order} onChange={(e) => refine({ order: e.target.value })}>
              <option value="evidence">{file ? "Latest signal" : hiring ? "Most listings" : "Most projects"}</option>
              {!file && <option value="date">{filters.window === "soon" ? "Next start" : "Newest first"}</option>}
              <option value="name">Company A–Z</option>
            </select>}
          </div>
        </div>
        {compared && !visible.length && <section className="mk-empty">
          <h3>No other companies share a topic in these results.</h3>
          <p>Try widening your search or comparing another company.</p>
        </section>}
        {!compared && !result.length && <section className="mk-empty">
          <h3>No companies match these filters.</h3>
          <p>Try fewer words, a wider date range or another source. Unknown facts don’t pass a filter.</p>
          <button className="btn" onClick={reset}>Reset search</button>
        </section>}
        {visible.slice(0, limit).map((company) => <SignalCard key={company.id} company={company} leadership={filtersUsed.leadership}
          similar={directory ? similar : null}
          badge={history.diff?.badges.get(company.row.key)}
          disabled={filters !== filtersUsed || count >= 50} selected={selectedIds.has(company.id)} {...{ onToggle, sheet, now }} />)}
        {limit < visible.length && <button className="btn mk-more" onClick={() => setLimit(limit + 24)}>Show more companies</button>}
        {hiring && remote?.more && !error && <button className="btn mk-more" disabled={busy}
          onClick={() => setPage(page + 1)}>Load more listings</button>}
      </section>
    </div>}
  </section>;
}
