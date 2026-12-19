import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext.jsx";
import { api } from "../api/client.js";
import useResource from "../api/useResource.js";
import Placement from "./Placement.jsx";
import { shortDate } from "./panel.js";
import "./evidence.css";

const sourceNames = { hiring: "Hiring", technology: "Tech directory", cordis: "EU projects", csv: "CSV" };

function Results() {
  const { data, error, refresh, loading } = useResource("/api/evidence/results");
  const [source, setSource] = useState("");
  const [order, setOrder] = useState("accepted");
  const segments = data?.segments ?? [];
  const rows = segments.filter(row => !source || source === row.source)
    .sort((a, b) => b[order] - a[order] || b.accepted - a.accepted || a.segment.localeCompare(b.segment));
  return <section className="ev-section" aria-label="Segment comparison">
    <div className="section-head">
      <div><h2>Which segments reached a meeting?</h2>
        <p className="muted">All campaigns saved from Find companies, including paused and cancelled campaigns.</p></div>
      <button className="btn" onClick={refresh} disabled={loading}>Refresh results</button>
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {loading && <p role="status">Checking accepted sends…</p>}
    {data && !segments.length && <div className="card">
      <h3>No accepted campaign emails yet</h3>
      <p>Save a shortlist, add a contact who requested an email, and approve a send. Drafts, test messages and uncertain sends stay out of these results.</p>
      <div className="actions">
        <Link className="btn primary" to="/companies">Build a shortlist</Link>
        <Link className="btn" to="/campaigns">Review campaigns</Link>
      </div>
    </div>}
    {segments.length > 0 && <>
      <div className="ev-columns">
        <label>Company source<select value={source} onChange={e => setSource(e.target.value)}>
          <option value="">All sources</option>
          {Object.entries(sourceNames).map(([key, name]) => <option value={key} key={key}>{name}</option>)}
        </select></label>
        <label>Sort by<select value={order} onChange={e => setOrder(e.target.value)}>
          <option value="accepted">Recipients</option><option value="meetings">Meetings</option>
          <option value="qualified">Qualified meetings</option><option value="interested">Interested replies</option>
          <option value="opt_outs">Opt-outs</option>
        </select></label>
      </div>
      {!rows.length && <p>No accepted sends for this source.</p>}
      {rows.map(row => <article className="card ev-group" key={row.source + ":" + row.segment}>
        <div className="section-head">
          <div>
            <div className="eyebrow">{sourceNames[row.source]} · {row.campaigns} {row.campaigns === 1 ? "campaign" : "campaigns"}</div>
            <h3>{row.segment}</h3>
          </div>
          {["technology", "cordis"].includes(row.source) && <Link className="btn small" to="/companies"
            state={{ directory: row.source, segment: row.segment }}>Explore this topic</Link>}
        </div>
        <div className="ev-ratio">
          <strong>{row.meetings} of {row.accepted}</strong> recipients have a recorded meeting
          <span aria-hidden="true"><i style={{width: 100 * row.meetings / row.accepted + "%"}} /></span>
        </div>
        <dl className="ev-stages">
          {[["Accepted emails", row.sends], ["Classified replies", row.classified],
            ["Needs review", row.review], ["Interested", row.interested], ["Qualified", row.qualified], ["Opted out", row.opt_outs]]
            .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>
      </article>)}
    </>}
    <details className="card ev-notes"><summary>What counts toward the results?</summary>
      <p>Each email address counts once per source and segment, even across campaigns. The same address can appear
        in different groups. Accepted emails count individual sends. Acceptance alone cannot show inbox placement.</p>
      <p>Only replies and bookings logged from the first accepted send attempt onward in the same campaign qualify.
        Classified replies include interested, declined, referral and objection labels. Needs review counts contacts with
        a reply marked for review. These groups can overlap. Opt-outs reflect current contact status.</p>
      <p>Recorded meetings include manual bookings and qualified meetings. Cancelled events are excluded when marked
        cancelled in Attainly. This comparison can’t show what caused a meeting.</p>
    </details>
  </section>;
}

function Pilot() {
  const { user } = useAuth();
  const request = useResource("/api/evidence/pilot");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const asked = request.data?.requested_at;
  async function change(event) {
    event.preventDefault();
    if (busy || !request.data) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const data = await api.post("/api/evidence/pilot", {interested: !asked, offer: request.data.offer});
      if (Boolean(data.requested_at) !== !asked) throw new Error("Request unconfirmed. Refresh and try again.");
      setNotice(asked ? "Request withdrawn." : "Interest recorded. No payment taken.");
      request.refresh();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="card ev-section">
    <div><p className="eyebrow">Optional agency pilot</p><h2>Check one client handoff</h2></div>
    <p>Considering a move between sending tools? Review one client's original opt-out list against up to three destination
      exports with the Attainly team. The proposed one-time price is <strong>US$750</strong>.</p>
    <p>Run the comparison locally, investigate missing blocks and keep a dated receipt. An unresolved mismatch stays on hold.
      Try the <a href="/app/agency.html">free self-service check</a> first.</p>
    <p>Registering interest places a request in the pilot review queue. It won’t start a subscription, grant access to
      your files or change your plan. Agree on scope, privacy and payment separately before sharing any client data.</p>
    {notice && <p className="notice" role="status">{notice}</p>}
    {(error || request.error) && <p role="alert" className="error">{error || request.error}
      <button className="btn small" onClick={request.refresh}>Refresh</button></p>}
    {request.data && <form className="ev-form" onSubmit={change}>
      {asked ? <p>Active request from {shortDate(asked)}. Withdraw it here to remove it from the active queue.</p> :
        <label className="ev-choice"><input type="checkbox" required />
          I’m considering the US$750 pilot. The Attainly operator may contact me about this request at {user.email}.
        </label>}
      <button disabled={busy || request.loading} className={asked ? "btn" : "btn primary"}>
        {asked ? "Withdraw request" : "Register interest"}
      </button>
    </form>}
  </section>;
}

export default function Evidence() {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const tabs = user?.role === "owner" ? {results: "Campaign results", placement: "Inbox placement", pilot: "Agency pilot"} :
    {results: "Campaign results"};
  const id = Object.hasOwn(tabs, params.get("view")) ? params.get("view") : "results";
  return <div className="ev-page">
    <div className="page-head"><div><h1>Evidence</h1><p className="muted">Compare recorded outcomes and check what’s still unknown.</p></div></div>
    <nav aria-label="Evidence views" className="ev-tabs">
      {Object.entries(tabs).map(([key, label]) =>
        <Link key={key} to={"/evidence?view=" + key} aria-current={id === key ? "page" : undefined}>{label}</Link>)}
    </nav>
    {id === "results" ? <Results /> : id === "placement" ? <Placement /> : <Pilot />}
  </div>;
}
