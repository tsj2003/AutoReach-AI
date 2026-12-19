import { useState } from "react";
import { categories } from "./review.js";
import { Check, Field, Icon, Logo, Training, date, number } from "./ui.jsx";

const plural = (n, term) => number(n) + " " + term + (n === 1 ? "" : "s");
const names = { hold: "On hold", awaiting_review: "Awaiting review", reviewed: "Review recorded" };

export function RoundLog({ data, print=false }) {
  return <ol className="timeline">
    {[{ file:data.source }, ...data.rounds].map((item, i) => {
      const { file, missing, newBlocks, restored, lost, counts } = item;
      return <li key={file.sha256}>
        <div className="row spread">
          <strong>{i ? "Check " + i : "Original"} · {file.type}</strong>
          <span className="small">{i ? date(item.checkedAt) : "Source record"}</span>
        </div>
        <p>{plural(file.distinctStops, "opt-out")} · {plural(file.duplicates, "repeated row")}
          {file.counts.contacts != null && " · " + plural(file.counts.contacts, "contact")}</p>
        {i > 0 && <p className={missing ? "rust" : "green"}>
          {number(missing)} missing · {number(newBlocks)} new · {number(restored)} recovered · {number(lost)} lost {i === 1 ? "from source" : "since prior check"}
        </p>}
        {i > 0 && Object.entries(counts).filter(([kind]) => kind !== "missing_stop").map(([kind, count]) =>
          <p className="small" key={kind}>{categories[kind][0]} · {number(count)}
            {item.documented.includes(kind) && " · documented by operator"}</p>)}
        {item.attestation && <p className="green small">Review recorded {date(item.attestation.at)}{i < data.rounds.length && " · superseded"}</p>}
        {file.exportedAt && <p className="small">Campaign export · {date(file.exportedAt)}</p>}
        {print ? <code>SHA-256 {file.sha256}</code> : <details>
          <summary>File fingerprint</summary><code>SHA-256 {file.sha256}</code>
        </details>}
      </li>;
    })}
  </ol>;
}

export function Totals({ data }) {
  const last = data.rounds.at(-1);
  return <div className="totals">
    {[
      ["Original opt-outs", data.source.distinctStops],
      ["All known", last.known],
      ["At destination", last.file.distinctStops],
      ["Missing now", last.missing],
    ].map(([label, n], i) => <div key={label} className={i === 3 ? (n ? "danger-stat" : "safe-stat") : ""}>
      <span>{label}</span><strong>{number(n)}</strong>
    </div>)}
  </div>;
}

function Declaration({ entry }) {
  const change = entry.baseline === null ? null : (entry.baseline - entry.minutes) * 100 / entry.baseline;
  return <div className="statement">
    <h3>Operator statement</h3>
    {change === null ? <p>Rehearsal {number(entry.minutes)} min · No baseline measured. Time savings unknown.</p> :
      <p>Baseline {number(entry.baseline)} min · Rehearsal {number(entry.minutes)} min · {Math.abs(change).toFixed(1)}% {change < 0 ? "more time" : "time saved"}</p>}
    <p>Client-confirmed discrepancy reported by operator · {entry.finding ? "Yes" : "No"}</p>
    <p className="small">Recorded {date(entry.at)}. These measurements and the second review are self-reported.</p>
  </div>;
}

export function Report({ data, onSave, verified=false, printing=false, busy=false }) {
  const latest = data.rounds.at(-1);
  return <section className="report">
    {printing && <Logo/>}
    <div className="row spread">
      <div>
        <p className="kicker">Client receipt</p>
        <h2>{data.training ? "Practice · " : ""}{names[data.status]}</h2>
      </div>
      {data.training && <Training example={data.sample}/>}
    </div>
    <p className="small">Review {data.id} · {data.mode === "lists" ? "Email opt-outs only" : "Campaign history"}</p>
    {verified && <p className="notice success">The source and {plural(data.rounds.length, "destination export")} reproduced the file counts and discrepancies.</p>}
    {verified && (data.priorChecks ?
      <p className="small">Earlier receipt matched · {plural(data.priorChecks, "prior check")} retained · {plural(data.rounds.length-data.priorChecks, "new export")}.</p> :
      <p className="small">No earlier receipt was compared. This check cannot rule out omitted history or a newer receipt.</p>)}
    <Totals data={data}/>
    <p>The declared counts matched the files. The original contained {plural(data.expectedOptOuts, "distinct email opt-out")}
      {data.expectedContacts != null && " and " + plural(data.expectedContacts, "contact")}.</p>
    {data.status !== "reviewed" && <p className="rust">This is an interim receipt. The review remains open.</p>}
    {latest.attestation && <Declaration entry={latest.attestation}/>}
    <p className="small">Only the supplied files were checked. File fingerprints cannot prove ownership, completeness, reviewer identity, payment or a change in a live system. This record never authorizes sending. Keep other restrictions in force.</p>
    {!printing && <div className="row report-actions">
      {onSave && <button className="primary" disabled={busy} onClick={onSave}><Icon name="save"/> Download client receipt</button>}
      <button disabled={busy} onClick={() => window.print()}><Icon name="print"/> Print report</button>
    </div>}
    {onSave && !printing && <p className="small">Share only after checking scope. The receipt contains counts, times and file fingerprints. Private names, addresses and evidence references stay out. Use <b>Verify receipt</b> with the unchanged source and every destination export. Guided examples include their own files.</p>}
    <h3>Evidence history</h3>
    <RoundLog data={data} print={printing}/>
  </section>;
}

export function Acknowledge({ review, run, busy }) {
  const [noBaseline, setNoBaseline] = useState(false);
  const entry = review.latest.approval;
  if (entry) return <div className="panel">
    <p className="kicker">Review recorded</p>
    <h2>{review.training ? "Practice complete" : "Rehearsal complete"}</h2>
    <p>Reviewed by {entry.reviewer} · {entry.reference}</p>
    <Declaration entry={entry}/>
    <p className="small">This check is read-only. A new destination export opens a new round and requires fresh review. No sending has been enabled.</p>
  </div>;
  function submit(e) {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    run("acknowledge", {
      reviewer: fields.get("reviewer"), reference: fields.get("reference"), confirmed: fields.get("confirmed") === "on",
      baseline: noBaseline ? null : Number(fields.get("baseline")), minutes: Number(fields.get("minutes")), finding: fields.get("finding") === "yes",
    });
  }
  return <form className="panel sign" onSubmit={submit}>
    <p className="kicker">Second review</p>
    <h2>Record the outcome</h2>
    <p className="muted">Have someone other than the assigned operators check the original records. Use measured end-to-end times. Leave comparisons out if no baseline was measured.</p>
    <fieldset disabled={busy}>
      <div className="pair">
        <Field label="Second reviewer" name="reviewer" placeholder="Name or initials"/>
        <Field label="Review reference" name="reference" placeholder="Client ticket or record ID"/>
        <Field key={noBaseline ? "unknown" : "measured"} label="Previous process (min)" numeric name="baseline"
          min={1} max={20160} disabled={noBaseline} required={!noBaseline} placeholder={noBaseline ? "Unavailable" : ""}/>
        <Field label="Rehearsal time (min)" numeric name="minutes" min={1} max={20160}/>
      </div>
      <Check required={false} checked={noBaseline} onChange={e => setNoBaseline(e.target.checked)}>
        No comparable baseline was measured. Record the outcome without claiming time savings.
      </Check>
      <label className="field"><strong>Did the client confirm a material discrepancy?</strong>
        <select name="finding" required defaultValue=""><option value="" disabled>Choose an outcome</option><option value="yes">Yes</option><option value="no">No</option></select>
      </label>
      <Check name="confirmed">A second person checked the scope, the records and all known opt-outs. The affected work stays paused.</Check>
      <button className="primary">{review.training ? "Record practice review" : "Record review"} <Icon name="ok"/></button>
    </fieldset>
    <p className="small">This records an operator statement. The app cannot verify a reviewer’s identity or confirm a provider change.</p>
  </form>;
}
