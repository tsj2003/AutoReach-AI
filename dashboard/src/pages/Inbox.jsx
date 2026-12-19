import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client.js";
import { checkReplies } from "../api/campaign.js";
import useResource from "../api/useResource.js";
import MeetingOptions from "../components/MeetingOptions.jsx";

const blocked = new Set(["do_not_contact", "unsubscribe", "out_of_office", "auto", "not_interested", "negative", "bounce"]);

function Reply({ reply, meetings, busy, run }) {
  const [changes, setChanges] = useState(null);
  const draft = changes ?? reply.suggested_reply ?? "";
  const base = `/api/inbox/${reply.id}`;
  const pending = ["pending", "approved"].includes(reply.status);
  const mayReply = pending && reply.prospect_email && !blocked.has(reply.classification?.toLowerCase());

  function send(event) {
    event.preventDefault();
    if (!mayReply || !draft.trim()) return;
    run("send", async () => {
      const result = await api.post(`${base}/send`, { body_text: draft.trim() });
      if (result.already_sent) return "This reply was already sent. No new email was requested.";
      if (result.sent !== true || result.dry_run) throw new Error("Sending wasn’t confirmed. Check your mailbox before retrying.");
      setChanges(null);
      return `Mailbox accepted your reply to ${reply.prospect_email}.`;
    });
  }

  function regenerate() {
    if (changes !== null && !window.confirm("Replace your unsaved changes with a new draft?")) return;
    run("generate", async () => {
      const result = await api.post(`${base}/regenerate-draft`, {});
      if (!result.ok || !result.suggested_reply?.trim()) throw new Error("No draft was returned. Write your own reply below.");
      setChanges(result.suggested_reply);
      return result.fallback_used ? "A fallback draft was returned. Check the wording before sending." : "New draft ready for review.";
    });
  }

  function discard() {
    if (!window.confirm("Discard this pending reply without sending an email?")) return;
    run("discard", async () => {
      await api.post(`${base}/discard`, {});
      return "Reply discarded. No email was sent.";
    });
  }

  return (
    <article className="card reply-card">
      <div className="section-head">
        <h2>{reply.prospect_name || reply.prospect_email || "Unknown sender"}</h2>
        <span className="pill">{reply.classification?.replaceAll("_", " ") || "Unclassified"} · {reply.status}</span>
      </div>
      <p className="muted">{reply.prospect_email} {reply.prospect_company && ` · ${reply.prospect_company}`}</p>
      <p className="eyebrow">Excerpt {reply.received_at && ` · ${new Date(reply.received_at).toLocaleString()}`}</p>
      <blockquote className="message-copy">{reply.snippet || "No excerpt was saved. Review the original email in Gmail."}</blockquote>
      {mayReply && (
        <form className="input-panel" onSubmit={send}>
          <label>Reply to {reply.prospect_email}
            <textarea required rows={5} value={draft} onChange={(e) => setChanges(e.target.value)}
              disabled={busy} placeholder="Write your response here" />
          </label>
          <div className="actions">
            <button className="btn primary" disabled={busy || !draft.trim()}>Approve & send reply</button>
            <button className="btn" type="button" disabled={busy} onClick={regenerate}>Generate draft</button>
          </div>
        </form>
      )}
      {pending && !mayReply && <p className="muted">Sending is unavailable for this reply.</p>}
      <MeetingOptions reply={reply} meetings={meetings} run={run} busy={busy} />
      {pending && <button className="btn danger" disabled={busy} onClick={discard}>Discard reply</button>}
    </article>
  );
}

function AttachPicker({ id, orphan, busy, run }) {
  const [query, setQuery] = useState("");
  const [prior, setPrior] = useState([]);
  const [cursor, setCursor] = useState("");
  const page = useResource(`/api/contacts?campaign_id=${id}&limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
  const contacts = [...prior, ...(page.data?.data || [])];
  const results = contacts.filter((p) => [p.email, p.full_name, p.company].join(" ").toLowerCase().includes(query.trim().toLowerCase()));

  function attach(contact) {
    if (!window.confirm(`Attach this reply to ${contact.email || contact.full_name} and stop their campaign sequence?`)) return;
    run("attach", async () => {
      await api.post(`/api/inbox/others/${orphan.id}/attach`, { prospect_id: contact.id });
      return "Reply attached for manual review. No response was sent.";
    });
  }

  return (
    <div className="input-panel">
      <label>Find a contact in this campaign
        <input type="search" placeholder="Email, name or company" value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <p className="muted small">{results.length} matches among {contacts.length} loaded contacts. Attaching stops the contact’s sequence.</p>
      {page.error && <div className="error" role="alert">{page.error} <button className="btn" onClick={page.refresh}>Retry</button></div>}
      <div className="contact-choices">
        {results.map((p) => (
          <button className="btn" disabled={busy} key={p.id} onClick={() => attach(p)}>
            {p.email || p.full_name} {p.company && ` · ${p.company}`}
          </button>
        ))}
      </div>
      {page.loading && <p role="status">Loading contacts…</p>}
      {page.data?.next_cursor && <button className="btn" disabled={busy || page.loading} onClick={() => {
        setPrior(contacts);
        setCursor(page.data.next_cursor);
      }}>Load more contacts</button>}
    </div>
  );
}

function Unmatched({ id, list, run, busy }) {
  const [attaching, setAttaching] = useState("");
  function ignore(orphan) {
    run("ignore", async () => {
      await api.post(`/api/inbox/others/${orphan.id}/ignore`, {});
      return "Reply removed from unmatched mail.";
    });
  }
  return (
    <>
      <p>Unmatched replies from all workspace mailboxes. Attach only if you can identify the original contact in this campaign.</p>
      {list.data?.length === 0 && <p className="card muted">No unmatched replies.</p>}
      {list.data?.map((o) => (
        <article className="card reply-card" key={o.id}>
          <h2>{o.from_name || o.from_email}</h2>
          <p className="muted">{o.from_email} · {o.subject || "No subject"}</p>
          <blockquote className="message-copy">{o.snippet || "No excerpt available."}</blockquote>
          <div className="actions">
            <button className="btn" disabled={busy} aria-expanded={attaching === o.id}
              onClick={() => setAttaching(attaching === o.id ? "" : o.id)}>Attach to contact</button>
            <button className="btn" disabled={busy} onClick={() => ignore(o)}>Ignore</button>
          </div>
          {attaching === o.id && <AttachPicker id={id} orphan={o} run={run} busy={busy} />}
        </article>
      ))}
    </>
  );
}

export default function Inbox() {
  const { id } = useParams();
  const [others, setOthers] = useState(false);
  const [limit, setLimit] = useState(20);
  const messages = useResource(`/api/inbox?campaign_id=${id}&limit=500`);
  const unmatched = useResource(others ? "/api/inbox/others" : null);
  const meetings = useResource(`/api/meetings?campaign_id=${id}`);
  const list = others ? unmatched : messages;
  const [action, setAction] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const status = useRef(null);
  const pending = useRef(false);
  const busy = action || list.loading || Boolean(list.error);

  function refresh() {
    messages.refresh();
    meetings.refresh();
    if (others) unmatched.refresh();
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
      setError(e.message);
    } finally {
      pending.current = false;
      setAction("");
      refresh();
      requestAnimationFrame(() => status.current?.focus());
    }
  }

  return (
    <div className="inbox">
      <Link to={`/campaigns/${id}`} className="eyebrow">Back to campaign</Link>
      <div className="page-head">
        <div>
          <h1>Inbox</h1>
          <p className="muted">Review the original thread in Gmail before replying. This page shows excerpts.</p>
        </div>
        <div className="actions">
          <button className="btn" onClick={refresh} disabled={action || list.loading}>Refresh list</button>
          <button className="btn primary" disabled={action || list.loading} onClick={() => run("sync", () => checkReplies(id))}>
            {action === "sync" ? "Checking…" : "Check for replies"}
          </button>
        </div>
      </div>
      {(error || notice) && (
        <p ref={status} tabIndex={-1} role={error ? "alert" : "status"} className={error ? "error" : "notice"}>{error || notice}</p>
      )}
      <div className="actions folder-buttons" role="group" aria-label="Inbox folder">
        <button className="btn" aria-pressed={!others} disabled={action} onClick={() => setOthers(false)}>Campaign replies</button>
        <button className="btn" aria-pressed={others} disabled={action} onClick={() => setOthers(true)}>Unmatched in workspace</button>
      </div>
      {list.error && <p className="error" role="alert">{list.error} <button className="btn" onClick={refresh}>Retry</button></p>}
      {!others && meetings.error && <p className="error" role="alert">Meeting history is unavailable. {meetings.error} <button className="btn" onClick={meetings.refresh}>Retry</button></p>}
      {list.loading && <p role="status">Loading messages…</p>}
      <div hidden={others}>
        {messages.data?.length === 0 && <p className="card muted">No replies recorded yet. Check for replies after sending your first email.</p>}
        {messages.data?.slice(0, limit).map((reply) => <Reply key={reply.id} reply={reply} meetings={meetings} busy={busy} run={run} />)}
        {messages.data?.length > limit && <button className="btn" onClick={() => setLimit(limit + 20)}>Show more replies</button>}
        {messages.data?.length === 500 && <p className="muted small">Only the most recent 500 replies are available here.</p>}
      </div>
      {others && <Unmatched id={id} list={unmatched} run={run} busy={busy} />}
    </div>
  );
}
