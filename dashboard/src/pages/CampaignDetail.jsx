import { useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client.js";
import { checkReplies, exportCampaign, money } from "../api/campaign.js";
import useResource from "../api/useResource.js";
import { useAuth } from "../contexts/AuthContext.jsx";
import CampaignSteps from "../components/CampaignSteps.jsx";
import LaunchChecks from "../components/LaunchChecks.jsx";
import ApprovalQueue from "../components/ApprovalQueue.jsx";
import MarketReport from "../components/MarketReport.jsx";

function Brief({ campaign }) {
  const steps = (campaign.sequence || []).filter((s) => s.channel === "email");
  const first = steps[0] || campaign;
  return (
    <section className="card review-brief">
      <div className="section-head">
        <h2>Campaign message</h2>
        {campaign.status !== "cancelled" && <Link className="btn small" to={`/campaigns/${campaign.id}/edit`}>Edit message & budget</Link>}
      </div>
      <dl>
        <div><dt>Audience</dt><dd>{campaign.icp_description || "Not set"}</dd></div>
        <div><dt>Offer</dt><dd>{campaign.offer || "Not set"}</dd></div>
        <div><dt>Monthly budget</dt><dd>{money(campaign.monthly_budget_cents)}</dd></div>
      </dl>
      {campaign.linkedin_paused ? <p className="notice">Add an email to continue with this campaign.</p> : (
        <>
          <h3>{first.subject_template || campaign.subject_template || "No saved subject"}</h3>
          <p className="message-copy">{first.body_template || campaign.body_template || "No saved message"}</p>
          {campaign.market && steps.length > 1 && <p className="muted small">Each follow-up needs approval.
            Attainly checks the original sender’s Gmail threads before sending. A changed or unavailable thread holds the draft.</p>}
          {steps.slice(1).map((step, i) => (
            <details key={i}>
              <summary>Follow-up {i + 1} · {step.wait_days} days later</summary>
              <h3>{step.subject_template || first.subject_template}</h3>
              <p className="message-copy">{step.body_template || first.body_template}</p>
            </details>
          ))}
        </>
      )}
      <p className="muted small">Contact fields are filled in on each individual draft. Changing this template leaves existing drafts unchanged.</p>
    </section>
  );
}

function CampaignActivity({ campaign }) {
  const [open, setOpen] = useState(false);
  const records = useResource(open ? `/api/operations/campaigns/${campaign.id}/proof-package` : null);
  const pnl = campaign.pnl;
  return (
    <section className="card activity">
      <h2>Recorded outcomes</h2>
      {pnl && (
        <dl>
          <div><dt>Booked</dt><dd>{pnl.booked_count}</dd></div>
          <div><dt>Qualified</dt><dd>{pnl.qualified_count}</dd></div>
          <div><dt>Qualified value</dt><dd>{money(pnl.revenue_cents)}</dd></div>
          <div><dt>Estimated cost</dt><dd>{money(pnl.cost_cents)}</dd></div>
        </dl>
      )}
      <p className="muted small">Qualified value uses the amount per qualified meeting. It excludes unqualified bookings and does not track payments. Send costs use an estimate of one US cent per successful email. Mailbox subscriptions are excluded.</p>
      <details onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>Meetings & recent activity</summary>
        {records.loading && <p role="status">Loading records…</p>}
        {records.error && <p role="alert" className="error">{records.error} <button className="btn" onClick={records.refresh}>Retry</button></p>}
        {records.data && (
          <>
            <h3>Meetings</h3>
            {records.data.outcomes.length === 0 && <p className="muted">No meetings recorded.</p>}
            {records.data.outcomes.map((meeting) => (
              <p key={meeting.meeting_id}>{new Date(meeting.scheduled_for).toLocaleString()} · {meeting.status}</p>
            ))}
            <h3>Recent activity</h3>
            {!records.data.recent_events.length && <p className="muted">No activity recorded.</p>}
            <ul className="event-list">
              {records.data.recent_events.map((event, index) => (
                <li key={index}>
                  <span>{event.kind.replace(/[._]/g, " ")}</span>
                  <time dateTime={event.occurred_at}>{new Date(event.occurred_at).toLocaleString()}</time>
                </li>
              ))}
            </ul>
          </>
        )}
      </details>
    </section>
  );
}

export default function CampaignDetail() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const { user } = useAuth();
  const operator = ["owner", "admin"].includes(user?.role);
  const campaign = useResource(`/api/campaigns/${id}`);
  const checks = useResource(operator ? `/api/operations/campaigns/${id}/launch-checklist` : null);
  const mail = useResource("/api/mailboxes");
  const [action, setAction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const status = useRef(null);
  const pending = useRef(false);
  const c = campaign.data;
  const base = `/api/campaigns/${id}`;

  function refresh() {
    campaign.refresh();
    checks.refresh();
    mail.refresh();
  }

  async function run(key, operation) {
    if (pending.current) return;
    pending.current = true;
    setAction(key);
    setNotice("");
    setError("");
    try {
      setNotice(await operation());
    } catch (e) {
      setError(e.message || "The operation could not be confirmed. Refresh the campaign before retrying.");
    } finally {
      if (key !== "export") refresh();
      pending.current = false;
      setAction("");
      requestAnimationFrame(() => status.current?.focus());
    }
  }

  function pause() {
    run("pause", async () => {
      await api.post(`${base}/pause`, {});
      return "Campaign paused. Activate it again when you’re ready.";
    });
  }

  function cancelCampaign() {
    if (!window.confirm(`Cancel “${c.customer_name}”? This stops future sends and frees a campaign slot. You can’t undo it. Past activity and contacts are retained.`)) return;
    run("cancel", async () => {
      await api.del(base);
      return "Campaign cancelled. Your recorded outcomes remain available.";
    });
  }

  if (!c && campaign.error) {
    return <div className="error" role="alert">{campaign.error} <button className="btn" onClick={refresh}>Retry</button> <Link to="/campaigns">All campaigns</Link></div>;
  }
  if (!c) return <p role="status">Loading campaign…</p>;

  const cancelled = c.status === "cancelled";
  const active = c.status === "active";
  const loading = campaign.loading || checks.loading || mail.loading;
  const stale = campaign.error || checks.error || mail.error;
  const ready = !loading && !stale && checks.data?.is_launch_ready === true && !c.linkedin_paused;
  const setup = params.get("setup") === "1" && !active && !cancelled;
  const needsReview = c.delivery_unknown?.length || c.delivery_reviews?.length;
  const clear = ready && c.audience_confirmed && !needsReview;
  const state = cancelled ? "Cancelled" : !active ? "Paused" : loading ? "Checking" : clear ? "Active" : "Needs attention";
  const badge = cancelled ? "cancelled" : active && clear ? "active" : "paused";
  const busy = action || Boolean(loading);

  return (
    <div className="campaign-detail">
      {setup && <CampaignSteps current={3} id={id} />}
      <div className="page-head">
        <div>
          <Link to="/campaigns" className="eyebrow">All campaigns</Link>
          <h1>{c.customer_name}</h1>
          <span className={`pill pill-${badge}`}>{state}</span>
        </div>
        <div className="actions">
          <Link className="btn" to={`/campaigns/${id}/contacts`}>Contacts ({c.prospect_count})</Link>
          <Link className="btn" to={`/campaigns/${id}/inbox`}>Inbox ({c.pending_replies} pending)</Link>
          <button className="btn" disabled={Boolean(action)} onClick={() => run("export", () => exportCampaign(id))}>
            {action === "export" ? "Exporting…" : "Export campaign"}
          </button>
          {active && <button className="btn" disabled={Boolean(action)} onClick={pause}>Pause</button>}
        </div>
      </div>
      <p className="small muted">Moving accounts? <a href="/app/handoff.html">Compare exports and opt-outs</a> or <a download="Attainly-handoff.html" href="/app/handoff.html">save the offline checker</a>.</p>
      {campaign.error && <p role="alert" className="error">This view may be out of date. {campaign.error} <button className="btn" onClick={refresh}>Retry</button></p>}
      {(notice || error) && (
        <p className={error ? "error" : "notice"} ref={status} tabIndex={-1} role={error ? "alert" : "status"}>
          {error || notice}
        </p>
      )}
      {c.delivery_reviews?.length > 0 && (
        <section className="notice" role="alert">
          <h2>Follow-ups on hold</h2>
          <p>A delivery report could not be matched to the intended recipient. Check the original mailbox before contacting anyone here. Showing up to 50 contacts.</p>
          <ul>{c.delivery_reviews.map((person) => <li key={person.id}>{person.email}</li>)}</ul>
        </section>
      )}
      {c.delivery_unknown?.length > 0 && (
        <section className="error" role="alert">
          <h2>Delivery unconfirmed</h2>
          <p>Check the sending mailbox’s Sent folder before taking any further action. A message may already have gone out.</p>
          <ul>
            {c.delivery_unknown.map((job) => (
              <li key={job.id}>{job.to_email || "Recipient unavailable"}{job.updated_at && ` · ${new Date(job.updated_at).toLocaleString()}`}</li>
            ))}
          </ul>
        </section>
      )}
      {c.market && <MarketReport campaign={c} refresh={refresh} />}
      <div className="setup-grid">
        <Brief campaign={c} />
        {operator && !cancelled ? (
          <LaunchChecks key={`${c.id}:${c.prospect_count}:${checks.data?.audience_revision || ""}`} campaign={c} checks={checks} mail={mail} refresh={refresh} ready={ready} run={run} busy={busy} />
        ) : !cancelled && <p className="notice">Ask the workspace owner or administrator to review and activate this campaign.</p>}
      </div>
      {!cancelled && (
        <ApprovalQueue campaign={c} run={run} busy={Boolean(busy)} canSend={active && ready && c.audience_confirmed} refresh={refresh} />
      )}
      <div className="section-head">
        <h2>Replies</h2>
        <div className="actions">
          <button className="btn" disabled={Boolean(busy)} onClick={() => run("sync", () => checkReplies(id))}>
            {action === "sync" ? "Checking…" : "Check for replies"}
          </button>
          <Link className="btn" to={`/campaigns/${id}/inbox`}>Open inbox</Link>
        </div>
      </div>
      {operator && <CampaignActivity campaign={c} />}
      {!cancelled && <button className="btn danger" onClick={cancelCampaign} disabled={Boolean(action)}>Cancel campaign</button>}
    </div>
  );
}
