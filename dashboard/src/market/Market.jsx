import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import AccountForm from "../components/AccountForm.jsx";
import { AttainlyLogo } from "../components/gojiberry/index.js";
import { api } from "../api/client.js";
import { useAuth } from "../contexts/AuthContext.jsx";
import { defaultDraft, idOf, matchesFor, payload, preview, selection } from "./data.js";
import Discover, { Evidence } from "./Discover.jsx";
import { Followups, Timeline } from "./Sequence.jsx";
import { openingFor, sequenceReview } from "./sequence.js";
import "./market.css";

const steps = ["Find companies", "Review shortlist", "Prepare campaign"];
const sources = { technology: "Technology directory", cordis: "EU projects", csv: "Your CSV", hiring: "Remote hiring" };

function download(list) {
  // Export research only. No contacts or job data.
  const rows = [["Company", "Segment", "Source", "Reference", "Credit"]];
  for (const { row, segment } of list) rows.push([
    row.name, row.source === "hiring" ? "" : segment, sources[row.source],
    row.project || row.source === "technology" ? row.url : "", row.project ?
      "© European Union, CORDIS · selected facts · https://creativecommons.org/licenses/by/4.0/" :
      row.source === "technology" ? "Wikidata · CC0" : "",
  ]);
  const quote = (value) => '"' + String(value).replace(/^[\s]*[=+\-@＝＋－＠]/u, (m) => "'" + m).replaceAll('"', '""') + '"';
  const data = rows.map((row) => row.map(quote).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\uFEFF" + data + "\r\n"], { type: "text/csv;charset=utf-8" }));
  a.download = "attainly-shortlist.csv";
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

function SelectedCompany({ item, sheet, now, edit, remove }) {
  const { row } = item;
  const matches = matchesFor(sheet, row);
  const held = sheet?.stops.has(item.email.trim().toLowerCase());
  const [show, setShow] = useState(Boolean(item.email));
  const [limit, setLimit] = useState(4);
  const suggestion = openingFor(item, now);
  return <article className="mk-company mk-review-row">
    <div className="mk-company-head">
      <div><h3>{row.name}</h3><span className="muted small">{sources[row.source]} · {item.segment}</span></div>
      <button type="button" className="mk-text" onClick={remove} aria-label={"Remove " + row.name}>Remove</button>
    </div>
    <Evidence row={row} now={now} />
    <label>Opening line <span className="muted small">(optional)</span>
      <textarea value={item.opening} rows={2} maxLength={180} placeholder="What specifically connects your offer to this business?"
        onChange={(e) => edit({ opening: e.target.value })} />
    </label>
    {suggestion && item.opening !== suggestion && <details className="mk-feedback">
      <summary>Suggest a line from this source</summary>
      <p>{suggestion}</p>
      <button type="button" className="btn small" onClick={() => edit({ opening: suggestion })}>
        {item.opening ? "Replace opening line" : "Use this line"}
      </button>
    </details>}
    {matches.length > 0 && <div className="mk-contacts">
      <strong>Possible matches in your CSV</strong>
      <p className="muted small">Confirm the company and person yourself. A match gives no permission to send.</p>
      {matches.slice(0, limit).map((c) => <div key={c.email} className="mk-line">
        <span>{[c.name, c.title, c.email].filter(Boolean).join(" · ")}
          {c.listed && <small className="mk-same">Same name and company domain as a listed {c.listed}. Check identity.</small>}
        </span>
        {c.held ? <strong className="mk-hold">Opted out</strong> :
          <button type="button" className="btn small" aria-pressed={item.email === c.email}
            onClick={() => { edit({ email: c.email, name: c.name || "", title: c.title || "" }); setShow(true); }}>
            {item.email === c.email ? "Selected" : "Use contact"}
          </button>}
      </div>)}
      {limit < matches.length && <button type="button" className="mk-text" onClick={() => setLimit(limit + 20)}>More contacts</button>}
    </div>}
    {show ? <>
      <div className="mk-contact-fields">
        <label>Email<input type="email" maxLength={254} value={item.email} autoComplete="off" onChange={(e) => edit({ email: e.target.value })} /></label>
        <label>Name<input maxLength={180} value={item.name} autoComplete="off" onChange={(e) => edit({ name: e.target.value })} /></label>
        <label>Job title<input maxLength={180} value={item.title} autoComplete="off" onChange={(e) => edit({ title: e.target.value })} /></label>
      </div>
      {held && <p role="alert" className="error">This address has opted out. Remove it before continuing.</p>}
      <button className="mk-text" type="button" onClick={() => { edit({ email: "", name: "", title: "" }); setShow(false); }}>Clear contact</button>
    </> : <button className="btn" type="button" onClick={() => setShow(true)}>Add a known contact</button>}
  </article>;
}

function Compose({ list, draft, edit, contacts, user, save, busy, back, now }) {
  const [index, setIndex] = useState(0);
  const [touch, show] = useState(0);
  const current = draft.followups[touch - 1] || draft;
  const report = sequenceReview(draft, list, now);
  const item = list[index] || list[0];
  const field = (key) => ({ value: draft[key], onChange: (e) => edit({ ...draft, [key]: e.target.value }) });
  const groups = new Map();
  for (const { segment } of list) groups.set(segment, (groups.get(segment) || 0) + 1);
  return <form onSubmit={save} aria-busy={busy}>
    <fieldset disabled={busy} className="mk-edit-grid">
      <section className="mk-card mk-inputs">
        <h2>Campaign details</h2>
        <label>Campaign name<input required maxLength={180} {...field("name")} placeholder="Client · project introductions" /></label>
        <label>Audience<input required maxLength={180} {...field("audience")} /></label>
        <label>What can you offer?
          <textarea required maxLength={750} rows={3} {...field("offer")} placeholder="Write a sentence you’d like in the email." />
        </label>
        <label>Monthly tracking budget (USD)
          <input required inputMode="decimal" type="number" min="0.01" max="10000000" step="0.01" {...field("budget")} />
        </label>
        <p className="muted small">A cost tracking limit. Saving a draft won’t place an order or buy contact data.</p>
        {contacts > 0 && <label>Permission source for these {contacts} {contacts === 1 ? "contact" : "contacts"}
          <input required maxLength={180} {...field("permission")} placeholder="How and when did they ask to hear from you?" />
        </label>}
        <h2>First email</h2>
        <label>Subject<input required maxLength={200} onFocus={() => show(0)} {...field("subject")} /></label>
        <label>Message<textarea required rows={9} maxLength={4000} onFocus={() => show(0)} {...field("message")} /></label>
        <p className="muted small">Use <code>{"{first_name}"}</code>, <code>{"{company}"}</code>, <code>{"{offer}"}</code> and <code>{"{icp_fact}"}</code> for the reviewed opening line.</p>
        <Followups {...{ draft, edit, show }} />
      </section>
      <div className="mk-preview-column">
        <section className="mk-card mk-inputs">
          <div className="mk-line"><h2>Draft preview</h2><span className="mk-badge">Nothing sent</span></div>
          <label>Preview company
            <select value={index} onChange={(e) => setIndex(Number(e.target.value))}>
              {list.map(({ row }, i) => <option key={idOf(row)} value={i}>{row.name}</option>)}
            </select>
          </label>
          <Timeline report={report} selected={touch} show={show} />
          <div className="mk-letter">
            <div className="muted small">{item.email || "Research only · no recipient"}</div>
            <h3>{preview(current.subject, item, draft.offer)}</h3>
            <div>{preview(current.message, item, draft.offer || "[Your offer]")}</div>
          </div>
          <p className="muted small">The greeting uses “there” without a name. Check the copy for each company.</p>
        </section>
        <section className="mk-card mk-inputs">
          <h2>Save for review</h2>
          <div>{[...groups].map(([name, n]) => <div key={name} className="mk-line"><span>{name}</span><b>{n}</b></div>)}</div>
          <div>{contacts} contacts · {list.length - contacts} companies without a contact</div>
          {draft.followups.length > 0 && <div>Up to {contacts * (draft.followups.length + 1)} individual approvals for this list.</div>}
          {user ? <>
            <p className="muted small">Save to {user.tenant_name}. Workspace opt-outs stay blocked. You’ll still need to activate the campaign and approve each email.</p>
            <button className="btn primary" type="submit">{busy ? "Saving…" : "Save paused campaign"}</button>
          </> : <>
            <p className="muted small">Sign in to save. Your selection and draft will stay in this tab during sign-in.</p>
            <Link className="btn primary" to="/companies?account=login">Sign in to save</Link>
            <Link className="btn" to="/companies?account=signup">Create workspace</Link>
          </>}
          <button type="button" className="mk-text" onClick={back}>Back to shortlist</button>
        </section>
      </div>
    </fieldset>
  </form>;
}

export default function Market() {
  const { user, loading, expireSession } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [list, setList] = useState([]);
  const [draft, setDraft] = useState(defaultDraft);
  const [sheet, setSheet] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const request = useRef(null);
  const heading = useRef(null);
  const feedback = useRef(null);
  const [now, setNow] = useState(Date.now);
  const auth = params.get("account");
  const contacts = list.filter((a) => a.email.trim()).length;

  useEffect(() => {
    const update = () => setNow(Date.now());
    const timer = window.setInterval(update, 30000);
    document.addEventListener("visibilitychange", update);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", update); };
  }, []);
  useEffect(() => {
    if (!auth) {
      document.title = steps[step] + " · Attainly";
      if (step > 0) heading.current?.focus({ preventScroll: true });
    }
    window.scrollTo(0, 0);
    return () => { document.title = "Attainly"; };
  }, [step, auth]);
  useEffect(() => {
    if (!list.length) return;
    const warn = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [list.length]);

  function problem(message) {
    setError(message);
    requestAnimationFrame(() => feedback.current?.focus());
  }
  function go(next) {
    if (pending.current) return;
    setError("");
    if (next === 2) {
      try { payload(list, null, sheet?.stops); }
      catch (e) { problem(e.message); return; }
      if (!draft.audience) {
        const tags = [...new Set(list.map((a) => a.segment))].slice(0, 3);
        setDraft({ ...draft, audience: tags.join(", ").slice(0, 180) });
      }
    }
    setStep(next);
    window.scrollTo(0, 0);
  }
  function remove(id) {
    setList((prev) => prev.filter((i) => idOf(i.row) !== id));
    if (list.length === 1) go(0);
  }
  function toggle(company) {
    setError("");
    if (list.some((i) => idOf(i.row) === company.id)) return remove(company.id);
    if (list.length >= 50) return problem("Review up to 50 companies per campaign.");
    const row = company.row;
    if (list.some(({ row: r }) => (r.domain && r.domain === row.domain) ||
      (r.name.toLowerCase() === row.name.toLowerCase() && r.source !== row.source))) {
      return problem("A company with this name or domain is already shortlisted. Review its source before adding another.");
    }
    setList((prev) => [...prev, selection(company)]);
  }
  async function save(event) {
    event.preventDefault();
    if (!user || pending.current) return;
    setError(""); setBusy(true); pending.current = true;
    try {
      const issue = sequenceReview(draft, list, now).errors[0];
      if (issue) throw new Error(issue);
      request.current ??= crypto.randomUUID();
      const body = payload(list, draft, sheet?.stops, request.current);
      const result = await api.post("/api/market/campaigns", body);
      if (!result?.id || (result.status !== "paused" && !result.replayed)) {
        throw new Error("The save wasn’t confirmed. Check Campaigns before retrying.");
      }
      navigate("/campaigns/" + encodeURIComponent(result.id), { replace: true });
    } catch (e) {
      if (e.status === 401) {
        expireSession();
        problem("Sign in again to save. Your shortlist is still in this tab.");
      } else problem(e.message || "Save failed. Check the campaign list before retrying.");
    } finally { pending.current = false; setBusy(false); }
  }
  const signingIn = auth === "login" || auth === "signup";
  return <>
    {signingIn && <AccountForm key={auth} creating={auth === "signup"} companyFlow />}
    <div className="market" hidden={signingIn}>
      <header className="mk-head">
        <div className="mk-bound mk-line">
          <Link to={user ? "/" : "/landing"} aria-label="Attainly home"><AttainlyLogo size={38} /></Link>
          <nav aria-label="Account">
            {user ? <Link className="btn" to="/">Open workspace</Link> :
              <Link className="btn" to="/companies?account=login">Sign in</Link>}
          </nav>
        </div>
      </header>
      <main className="mk-bound">
        <div className="mk-title mk-line">
          <div><h1 tabIndex={-1} ref={heading}>{steps[step]}</h1>
            <p className="muted">{[
              "Search tech companies, EU projects, remote jobs or your own list.",
              "Check the source and edit each opening line. Companies can stay on the list without a contact.",
              "Preview each email for every company. Add up to two optional follow-ups.",
            ][step]}</p>
          </div>
          <nav className="mk-steps" aria-label="Campaign preparation">
            {["Search", "Shortlist", "Draft"].map((label, i) =>
              <button disabled={busy || (i > 0 && !list.length) || (step === 0 && i === 2)} key={label}
                aria-current={step === i ? "step" : undefined} onClick={() => go(i)}>
                <span>{i + 1}</span>{label}{i === 1 && !!list.length && " (" + list.length + ")"}
              </button>)}
          </nav>
        </div>
        {error && <div className="error" ref={feedback} tabIndex={-1} role="alert">{error}</div>}
        <Discover selected={list} onToggle={toggle} sheet={sheet} setSheet={setSheet} now={now} {...{ user, draft, setDraft }}
          onRefresh={() => setNow(Date.now())} active={step === 0} />
        {step === 1 && <section className="mk-review-grid">
          <div>
            {list.map((item, i) => <SelectedCompany key={idOf(item.row)} {...{ item, sheet, now }}
              edit={(patch) => setList((prev) => prev.map((x, j) => j === i ? { ...x, ...patch } : x))}
              remove={() => remove(idOf(item.row))} />)}
          </div>
          <div className="mk-card mk-inputs mk-summary">
            <h2>{list.length} {list.length === 1 ? "company" : "companies"} selected</h2>
            <div className="mk-line"><span>With a contact</span><b>{contacts}</b></div>
            <div className="mk-line"><span>Research only</span><b>{list.length - contacts}</b></div>
            <p className="muted small">Use only contacts you have permission to email. Public information and hiring activity don’t establish consent or buying intent.</p>
            <button className="btn primary" onClick={() => go(2)}>Prepare campaign</button>
            <button className="btn" onClick={() => download(list)}>Download companies</button>
            <p className="muted small">The CSV excludes contacts and job details.</p>
            <button className="mk-text" onClick={() => go(0)}>Back to search</button>
          </div>
        </section>}
        {step === 2 && <Compose {...{ list, draft, contacts, user, save, now }} edit={setDraft}
          busy={busy || loading} back={() => go(1)} />}
      </main>
      {step === 0 && !!list.length && <div className="mk-tray">
        <div className="mk-bound mk-line">
          <div><strong aria-live="polite">{list.length} selected</strong><span className="mk-hint"> · up to 50 per campaign</span></div>
          <button className="btn" onClick={() => go(1)}>Review shortlist <span aria-hidden="true">→</span></button>
        </div>
      </div>}
    </div>
  </>;
}
