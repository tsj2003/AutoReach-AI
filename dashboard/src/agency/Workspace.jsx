import { useState, useEffect } from "react";
import { categories, locked, MAX_ROUNDS } from "./review.js";
import { Acknowledge, Report, RoundLog, Totals } from "./Report.jsx";
import { Alert, Check, Field, FileBox, Icon, Training, number } from "./ui.jsx";
import { Formats } from "./Start.jsx";

function Records({ group, total, query }) {
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState(null);
  useEffect(() => {
    let active = true;
    setResult(null);
    const timer = setTimeout(() => {
      query({ kind: group, search, offset }).then((data) => { if (active) setResult(data); });
    }, search ? 150 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [group, offset, search, query]);

  return <div className="records">
    {total > 10 && <input type="search" autoComplete="off" aria-label="Find a record" placeholder="Find an email or record ID"
      value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }}/>}
    {!result ? <p className="small" role="status">Reading local records…</p> :
      !result.rows.length ? <p className="small">No matching records.</p> :
      <ul className="record-list">
        {result.rows.map(({ ref, email, previous }, i) => <li key={offset + i}>
          <b>{email || ref}</b>
          {email && ref && <code>{ref}</code>}
          {previous && <span className="small">{previous}</span>}
        </li>)}
      </ul>}
    {result?.total > 20 && <div className="row spread pagination">
      <p>{number(offset+1)}–{number(offset+result.rows.length)} of {number(result.total)}</p>
      <div className="row">
        <button disabled={!offset} onClick={() => setOffset(offset - 20)}>Previous</button>
        <button disabled={offset + result.rows.length >= result.total} onClick={() => setOffset(offset + 20)}>Next</button>
      </div>
    </div>}
  </div>;
}

function Group({ kind, review, run, busy, query }) {
  const item = review.latest.decisions[kind];
  const hold = locked(kind);
  const total = review.latest.counts[kind];
  function decide(e) {
    e.preventDefault();
    const values = new FormData(e.currentTarget);
    run("decide", { kind, owner: values.get("owner"), reference: values.get("reference") || "" });
  }
  return <section className="group">
    <h3>{categories[kind][0]} · {number(total)}</h3>
    <p className="muted">{categories[kind][1]}</p>
    {hold && <p className="held"><Icon name="lock" size={16}/> A new export is required to clear this hold.</p>}
    <Records group={kind} total={total} query={query}/>
    <form className="assign" onSubmit={decide}>
      <fieldset disabled={busy || Boolean(review.latest.approval)}>
        <div className={hold ? "row aline" : "pair"}>
          <Field label="Group owner" name="owner" defaultValue={item.owner}/>
          {!hold && <Field label="Evidence reference" name="reference" required={false} defaultValue={item.reference} placeholder="Ticket ID or case code"/>}
          <button>{hold ? "Save owner" : "Save group"}</button>
        </div>
      </fieldset>
      <p className="small">Assigned to <b>{item.owner}</b>{item.reference && " · Documented under " + item.reference}</p>
      {!hold && <p className="small">Leave the reference blank until every record in this group has been reviewed. Use an external evidence ID, never a message body.</p>}
    </form>
  </section>;
}

function Queue({ review, busy, run, query, save }) {
  const keys = Object.keys(review.latest.counts);
  const [selected, setSelected] = useState(review.blockers[0] || keys[0]);
  return <div className="panel">
    <div className="row spread">
      <p className="kicker">Private work queue</p>
      <button className="mini" onClick={() => save("queue")} disabled={busy}><Icon name="save" size={16}/> Save private tasks</button>
    </div>
    {keys.length > 1 && <div className="row choices">
      {keys.map((k) => <button className="mini" key={k} aria-pressed={k === selected} onClick={() => setSelected(k)}>
        {locked(k) && <Icon name="lock" size={14}/>}
        {review.latest.decisions[k].reference && <Icon name="ok" size={14}/>}
        {categories[k][0]} ({number(review.latest.counts[k])})
      </button>)}
    </div>}
    <Group key={selected} kind={selected} review={review} busy={busy} run={run} query={query}/>
  </div>;
}

function Correct({ review, save, run, busy, pending, setPending, error, clearError }) {
  const { latest, sample, rounds, config } = review;
  const [sameClient, checkAccess] = useState(false);
  const [total, setTotal] = useState("");
  const files = pending || [];
  const ready = files.length === 1 && sameClient && total !== "" && Number.isSafeInteger(Number(total)) && Number(total) >= 0 && Number(total) <= 250000;
  const campaign = config.mode === "campaign" || !!latest.file.exportedAt;
  return <aside className="corrections">
    {latest.known > 0 && <section className="panel restore">
      <p className="kicker">Opt-out recovery</p>
      <h3>{number(latest.known)} known {latest.known === 1 ? "address" : "addresses"}</h3>
      <p className="muted">The combined list keeps every email opt-out from the original and all destination checks.</p>
      {latest.missing > 0 && <button className="wide primary" disabled={busy || !!pending} onClick={() => save("missing")}>
        <Icon name="save"/> Save missing opt-outs ({number(latest.missing)})</button>}
      <button className="wide" disabled={busy || !!pending} onClick={() => save("combined")}><Icon name="save"/> Save combined blocklist</button>
      <p className="small rust">Private CSV. Import only as a blocklist. Never use it as a contact list.</p>
    </section>}
    {sample ? <section className="panel guide">
      <p className="kicker">Example · {rounds.length} of 3</p>
      {rounds.length === 1 ? <>
        <h3>Four here, four there.</h3>
        <p>Oak is missing and Elm is new. In the next export Oak returns, but the destination drops Elm.</p>
        <button className="wide primary" disabled={busy} onClick={() => run("append")}>Test the first repair <Icon name="arrow"/></button>
      </> : rounds.length === 2 ? <>
        <h3>A new gap appeared</h3>
        <p>The original four match. Elm still needs to stay blocked because it appeared at the destination.</p>
        <button className="wide primary" disabled={busy} onClick={() => run("append")}>Check the full repair <Icon name="arrow"/></button>
      </> : <>
        <h3>All five are accounted for</h3>
        <p>The third export contains all five known blocks. A client can replay the checks independently, even if the review is still open.</p>
      </>}
    </section> : <section className="panel next">
      <p className="kicker">Next check</p>
      <h3>Recheck the destination</h3>
      {rounds.length === MAX_ROUNDS ? <p>All {MAX_ROUNDS} checks are used. Keep the original records, combined blocklist and receipt. Continue with the source owner.</p> :
        <>
          <p className="muted">Apply changes outside Attainly, then export again. A new check supersedes earlier decisions.</p>
          <fieldset disabled={busy}>
          <FileBox label="Fresh destination export" files={files} accept={campaign ? ".json" : ".csv,.json"}
            hint={campaign ? "Attainly JSON" : "CSV or JSON"} onPick={(f) => { clearError(); setPending(f.length ? f : null); setTotal(""); checkAccess(false); }}/>
          {pending && <>
            <Field label="New destination opt-outs" numeric placeholder="Distinct emails in the system" value={total}
              onChange={(e) => { setTotal(e.target.value); clearError(); }}/>
            <Check checked={sameClient} onChange={(e) => checkAccess(e.target.checked)}>
              This is a fresh export from the same client and scope. Sending remains paused.
            </Check>
            <Alert>{files.length > 1 ? "Choose a single export." : error}</Alert>
            <button className="wide primary" disabled={busy || !ready} onClick={() => run("append", {file:files[0],sameClient,destinationCount:Number(total)})}>
              <Icon name="replay"/> {busy ? "Checking…" : "Run new check"}
            </button>
            <button className="wide" disabled={busy} onClick={() => { setPending(null); clearError(); }}>Discard selection</button>
          </>}
          </fieldset>
        </>}
      <Formats/>
    </section>}
  </aside>;
}

function Overview({ review, report }) {
  const { latest, blockers } = review;
  const active = Boolean(blockers.length);
  const title = latest.missing ? number(latest.missing) + (latest.missing === 1 ? " missing opt-out" : " missing opt-outs")
    : latest.approval ? "Review recorded" : active ? "Records need review" : "Ready for second review";
  return <section className={"overview " + (active ? "on-hold" : "matched")}>
    <div className="row spread">
      <div className="row"><span className="status"><Icon name={active ? "pause" : "ok"}/>{active ? "On hold" : "All known opt-outs present"}</span>
        <span className="small">Check {review.rounds.length} · {review.config.mode === "lists" ? "Email opt-outs" : "Campaign history"}</span></div>
      {review.training && <Training example={review.sample}/>}
    </div>
    <h1 tabIndex="-1">{title}</h1>
    <p>{review.config.client} · {review.config.owner} · <span className="small">Review {review.id.slice(0,8)}</span></p>
    <Totals data={report}/>
    <p className="change">{number(latest.newBlocks)} new at destination · {number(latest.restored)} recovered · {number(latest.lost)} lost {review.rounds.length === 1 ? "from source" : "since last check"}</p>
  </section>;
}

export default function Workspace({ review, report, run, busy, save, pending, setPending, clearError, error, query, tab, setTab }) {
  const hasGroups = Object.keys(review.latest.counts).length > 0;
  const remaining = review.blockers.length;
  return <main className="workspace">
    <Overview review={review} report={report}/>
    <nav aria-label="Review sections" className="tabs">
      {[["work", "Review"], ["history","History (" + review.rounds.length + ")"], ["report","Client receipt"]].map(([key,label]) =>
        <button key={key} disabled={busy || !!pending} aria-pressed={tab === key}
          onClick={() => { clearError(); setTab(key); }}>{label}</button>)}
    </nav>
    {!pending && <Alert>{error}</Alert>}
    {tab === "work" && <div className="work-grid">
      <div>
        {pending ? <section className="panel pending" role="status">
          <Icon name="clock" size={32}/>
          <h2>New file awaiting a check</h2>
          <p>The numbers above belong to the last completed check. Run the new comparison or discard this selection before saving a receipt.</p>
        </section> : <>
          {!remaining && (review.sample ? <section className="panel sample-replay">
            <p className="kicker">Try the client’s view</p>
            <h2>Can you reproduce the result?</h2>
            <p>Download the example receipt, then close this review. Choose <b>Verify receipt</b> and select the downloaded JSON. The fictional exports are built in.</p>
            <button className="primary" disabled={busy} onClick={() => save("receipt")}><Icon name="save"/> Download example receipt</button>
            <p className="small">The sample stays open for review. A real handoff needs a second person and independent evidence.</p>
          </section> : <Acknowledge key={review.rounds.length} review={review} run={run} busy={busy}/>)}
          {hasGroups && <Queue key={review.rounds.length} review={review} busy={busy} run={run} query={query} save={save}/>}
        </>}
      </div>
      <Correct key={review.rounds.length} {...{review, save, run, busy, pending, setPending, error, clearError}}/>
    </div>}
    {tab === "history" && <section className="panel history">
      <h2>Every check in this review</h2>
      <p className="muted">A new export never removes a known opt-out. Each change requires a fresh review.</p>
      <RoundLog data={report}/>
      <details>
        <summary>Private assignments and evidence</summary>
        {review.rounds.map((r, i) => <section key={r.file.sha256}>
          <h3>Check {i+1}</h3>
          {Object.entries(r.decisions).map(([key, d]) => <p key={key}>{categories[key][0]} · {d.owner} · {d.reference || (locked(key) ? "Held" : "Pending")}
            {d.priorOwners.length > 0 && " · Previously assigned to " + d.priorOwners.join(", ")}</p>)}
          {r.approval ? <p>Review recorded by {r.approval.reviewer} · {r.approval.reference}</p> : <p>No second review recorded.</p>}
        </section>)}
      </details>
    </section>}
    {tab === "report" && <div className="panel receipt"><Report data={report} onSave={() => save("receipt")} busy={busy}/></div>}
  </main>;
}
