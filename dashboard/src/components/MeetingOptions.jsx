import { useState } from "react";
import { api } from "../api/client.js";
import { connectGoogle } from "../api/connectGoogle.js";
import useResource from "../api/useResource.js";
import GoogleConsent from "./GoogleConsent.jsx";

const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

function localTime(iso) {
  return new Date(iso).toLocaleString(undefined, { timeZone: timezone, dateStyle: "medium", timeStyle: "short" });
}

function Invite({ reply, run, busy }) {
  const account = useResource("/api/calendar/status");
  const calendar = account.data;
  const [selected, setSelected] = useState("");
  const [consent, setConsent] = useState(false);
  const query = new URLSearchParams({ timezone, days: 7, max_slots: 8, slot_minutes: 30 });
  if (calendar?.mailbox_id) query.set("mailbox_id", calendar.mailbox_id);
  const availability = useResource(calendar?.connected ? `/api/calendar/freebusy?${query}` : null);
  const schedule = availability.data;
  const chosen = schedule?.slots?.find((slot) => slot.start_iso === selected);
  const issue = account.error || availability.error;

  function invite() {
    if (!chosen) return;
    run("invite", async () => {
      const result = await api.post(`/api/inbox/${reply.id}/book-meeting`, {
        start_iso: chosen.start_iso, end_iso: chosen.end_iso,
        timezone, mailbox_id: schedule.mailbox_id,
      });
      if (result.already_booked) return "This meeting was already booked. No new invite was requested.";
      if (!(result.event_id || result.gcal_event_id)) throw new Error("No event was confirmed. Check your calendar before retrying.");
      return `Google created an event for ${localTime(chosen.start_iso)} (${timezone}). An invitation was requested.`;
    });
  }

  if (account.loading || availability.loading) return <p role="status">Checking calendar availability…</p>;
  if (issue) return (
    <div className="error" role="alert">
      {issue} <button className="btn" onClick={() => { setSelected(""); account.refresh(); availability.refresh(); }}>Retry</button>
    </div>
  );
  if (!calendar?.connected) return (
    <div className="input-panel">
      <p>Connect your calendar to review free times before inviting anyone. Save any edits before leaving the page.</p>
      <button className="btn" disabled={busy} onClick={() => setConsent(true)}>
        {calendar?.needs_reconsent ? "Reconnect" : "Connect"} Google Calendar</button>
      {consent && <GoogleConsent booking mailbox={{email_address: calendar?.email}}
        onCancel={() => setConsent(false)} onProceed={() => {
          setConsent(false);
          run("connect", async () => {
            await connectGoogle("calendar", calendar?.mailbox_id);
            return "Opening Google…";
          });
        }} />}
    </div>
  );
  return (
    <div className="input-panel">
      <p>Free times on {schedule?.email || calendar.email} over the next seven days.</p>
      {!schedule?.slots?.length ? (
        <p className="muted">No available half-hour slots returned.</p>
      ) : (
        <>
          <label>Agreed time ({timezone})
            <select value={selected} onChange={(e) => setSelected(e.target.value)} disabled={busy}>
              <option value="">Choose a 30-minute slot</option>
              {schedule.slots.map((slot) => (
                <option key={slot.start_iso} value={slot.start_iso}>{localTime(slot.start_iso)}</option>
              ))}
            </select>
          </label>
          {chosen && <p className="notice">Google will invite {reply.prospect_email} to a 30-minute event at {localTime(selected)} ({timezone}).</p>}
        </>
      )}
      <div className="actions">
        <button className="btn" disabled={busy} onClick={() => { setSelected(""); availability.refresh(); }}>Refresh times</button>
        <button className="btn primary" disabled={busy || !chosen} onClick={invite}>
          {busy === "invite" ? "Requesting invitation…" : "Create event & invite"}
        </button>
      </div>
    </div>
  );
}

function Record({ reply, run, busy }) {
  const [time, setTime] = useState("");
  const future = time && new Date(time).getTime() > Date.now();
  function record(event) {
    event.preventDefault();
    if (!future) return;
    run("record", async () => {
      const result = await api.post("/api/meetings", {
        campaign_id: reply.engagement_id,
        prospect_id: reply.prospect_id,
        reply_id: reply.id,
        scheduled_for: new Date(time).toISOString(),
      });
      if (!result.id) throw new Error("No meeting record was confirmed. Refresh before retrying.");
      return `Meeting recorded for ${localTime(result.scheduled_for)} (${timezone}). No invitation was sent.`;
    });
  }

  return (
    <form className="input-panel" onSubmit={record}>
      <p>Use this when the meeting is already agreed. This records the outcome in Attainly only. No invitation will be sent.</p>
      <label>Agreed date & time ({timezone})
        <input type="datetime-local" required value={time} disabled={busy} onChange={(e) => setTime(e.target.value)} />
      </label>
      {time && !future && <p className="error" role="alert">Choose a future time.</p>}
      <button className="btn primary" disabled={!future || busy}>
        {busy === "record" ? "Recording…" : "Record meeting"}
      </button>
    </form>
  );
}

function Outcome({ meeting, run, busy }) {
  const [status, setStatus] = useState(meeting.status);
  const future = new Date(meeting.scheduled_for).getTime() > Date.now();
  const save = () => run("outcome", async () => {
    const result = await api.post(`/api/meetings/${meeting.id}/status`, { status });
    if (!result.ok) throw new Error("The meeting status could not be confirmed.");
    return "Meeting record updated in Attainly. No calendar event or invitation was changed.";
  });
  return (
    <details>
      <summary>Update meeting outcome</summary>
      <p>Updates the workspace record only. Qualify a meeting after the contact attends and you confirm a fit.</p>
      <div className="site-input">
        <select aria-label="Meeting outcome" value={status} disabled={busy} onChange={(e) => setStatus(e.target.value)}>
          <option value="booked">Booked</option>
          <option value="qualified" disabled={future}>Qualified</option>
          <option value="no_show" disabled={future}>No show</option>
          <option value="cancelled">Cancelled</option>
        </select>
        <button className="btn" disabled={busy || status === meeting.status} onClick={save}>Save outcome</button>
      </div>
    </details>
  );
}

export default function MeetingOptions({ reply, meetings, run, busy }) {
  const [method, setMethod] = useState("");
  const prior = meetings.data?.find((m) => m.reply_id === reply.id)
    || meetings.data?.find((m) => m.status !== "cancelled" && m.prospect_id === reply.prospect_id);
  if (prior || reply.gcal_event_id) {
    const link = reply.gcal_html_link || reply.meet_link;
    return (
      <div className="notice">
        Meeting {prior ? `${prior.status.replaceAll("_", " ")} · ${localTime(prior.scheduled_for)} (${timezone})` : "recorded on Google Calendar"}.
        {" "}{/^https:\/\/(?:calendar|meet|www)\.google\.com\//.test(link) && (
          <a href={link} target="_blank" rel="noopener noreferrer">Open in Google</a>
        )}
        {prior && !meetings.error && <Outcome key={prior.id} meeting={prior} run={run} busy={busy || meetings.loading} />}
      </div>
    );
  }
  if (meetings.error || meetings.loading || !reply.interested || !reply.prospect_email || reply.status === "discarded") return null;
  return (
    <div className="meeting-options">
      <div className="actions">
        <button className="btn" disabled={busy} aria-expanded={method === "record"}
          onClick={() => setMethod(method === "record" ? "" : "record")}>Record agreed meeting</button>
        <button className="btn" disabled={busy} aria-expanded={method === "invite"}
          onClick={() => setMethod(method === "invite" ? "" : "invite")}>Find a time on Google Calendar</button>
      </div>
      {method === "record" && <Record reply={reply} run={run} busy={busy} />}
      {method === "invite" && <Invite reply={reply} run={run} busy={busy} />}
    </div>
  );
}
