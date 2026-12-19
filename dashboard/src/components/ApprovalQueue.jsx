import { useState } from "react";
import { api } from "../api/client.js";

function Draft({ job, id, run, busy, canSend }) {
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState(job.subject || "");
  const [body, setBody] = useState(job.body_text || "");
  const risk = job.deliverability_risk;
  const path = (action) => `/api/campaigns/${id}/${action}-job/${job.id}`;

  function save(event) {
    event.preventDefault();
    run("edit", async () => {
      const result = await api.post(path("edit"), { subject: subject.trim(), body_text: body.trim() });
      setEditing(false);
      return result.copy_quality_error
        ? `Draft saved. Review this issue before sending. ${result.copy_quality_error}`
        : "Draft saved. Review it before approving.";
    });
  }

  function approve() {
    run("approve", async () => {
      const result = await api.post(path("approve"), {});
      if (result.dry_run) return "Test run completed. No email was sent.";
      if (result.sent === true) return `Mailbox accepted the email to ${job.to_email}.`;
      if (result.error) throw new Error(`Send not confirmed. ${result.error}`);
      return "Send not confirmed. Check the activity log before retrying.";
    });
  }

  function regenerate() {
    if (!window.confirm("Replace this draft? If generation is unavailable the saved template may be used.")) return;
    run("regenerate", async () => {
      const result = await api.post(path("rerun"), {});
      if (!result.ok) throw new Error("A new draft was not confirmed. Refresh and check the current draft.");
      return result.personalized
        ? "New draft ready. Check the message before approving."
        : "Personalization was unavailable. Review the fallback draft before approving.";
    });
  }

  function reject() {
    run("reject", async () => {
      await api.post(path("reject"), {});
      return `Rejected the draft for ${job.to_email}.`;
    });
  }

  function snooze() {
    run("snooze", async () => {
      const until = new Date(Date.now() + 3 * 86400000).toISOString();
      await api.post(path("snooze"), { until });
      return `Draft set aside until ${new Date(until).toLocaleDateString()}.`;
    });
  }

  return (
    <article className="card approval-draft">
      <p className="eyebrow">To {job.to_email || "Address unavailable"}</p>
      {job.step > 1 && <p className="muted small">Follow-up {job.step - 1} · Check the conversation before you approve.</p>}
      {job.send_hold && <p className="notice">On hold · {job.send_hold} Review the issue before approving again.</p>}
      {job.copy_quality_error && <p className="error">{job.copy_quality_error}</p>}
      {risk && risk.level === "block" && (
        <p className="notice">This draft has a high delivery risk. Review and revise it before sending.</p>
      )}
      {job.signal_stack?.evidence?.length > 0 && (
        <details>
          <summary>Source notes</summary>
          <ul>{job.signal_stack.evidence.map((signal, i) => <li key={i}>{signal.summary || signal.signal_type}</li>)}</ul>
        </details>
      )}
      {editing ? (
        <form className="input-panel" onSubmit={save}>
          <label>Subject<input required value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
          <label>Message<textarea required rows={7} value={body} onChange={(e) => setBody(e.target.value)} /></label>
          <div className="actions">
            <button className="btn primary" disabled={busy || !subject.trim() || !body.trim()}>Save draft</button>
            <button type="button" className="btn" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </form>
      ) : (
        <>
          <h3>{job.subject || "Missing subject"}</h3>
          <p className="message-copy">{job.body_text || "Missing email body"}</p>
          <div className="actions">
            <button className="btn primary" onClick={approve}
              disabled={busy || !canSend || !job.to_email || !job.subject || !job.body_text || Boolean(job.copy_quality_error)}>
              Approve & send
            </button>
            <button className="btn" disabled={busy} onClick={() => {
              setSubject(job.subject || ""); setBody(job.body_text || ""); setEditing(true);
            }}>Edit draft</button>
            <button className="btn" disabled={busy} onClick={regenerate}>Regenerate draft</button>
            <button className="btn" disabled={busy} onClick={snooze}>Snooze 3 days</button>
            <button className="btn danger" disabled={busy} onClick={reject}>Reject</button>
          </div>
        </>
      )}
    </article>
  );
}

export default function ApprovalQueue({ campaign, run, busy, canSend, refresh }) {
  const [limit, setLimit] = useState(10);
  const all = campaign.jobs_awaiting_approval || [];
  const due = all.filter((job) => !job.snoozed_until || new Date(job.snoozed_until) <= new Date());
  return (
    <section id="drafts" className="approval-queue" aria-labelledby="drafts-heading">
      <div className="section-head">
        <h2 id="drafts-heading">Drafts for review ({due.length})</h2>
        <button className="btn small" onClick={refresh} disabled={busy}>Refresh drafts</button>
      </div>
      {all.length > due.length && <p className="muted">{all.length - due.length} snoozed. Refresh after they are due.</p>}
      {!due.length && (
        <p className="card muted">{campaign.status === "active"
          ? "No drafts are waiting for approval. Prepare drafts or refresh after the next scheduled email."
          : "Once you activate the campaign, each due draft will appear here for review."}</p>
      )}
      {!!due.length && !canSend && <p className="notice">The campaign must be active and pass its checks before you can approve a send.</p>}
      {due.slice(0, limit).map((job) => (
        <Draft key={job.id} job={job} id={campaign.id} run={run} busy={busy} canSend={canSend} />
      ))}
      {due.length > limit && <button className="btn" onClick={() => setLimit(limit + 10)}>Show more drafts</button>}
    </section>
  );
}
