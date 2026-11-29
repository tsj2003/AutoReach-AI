import React, { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client.js";
import {
  CornerBrackets,
  PulseDot,
  HeaderTag,
  GradientPill,
} from "../components/gojiberry/index.js";

export default function Inbox() {
  const { id } = useParams();
  const [folder, setFolder] = useState("primary");
  const [replies, setReplies] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [others, setOthers] = useState([]);
  const [err, setErr] = useState("");
  const [sentBanner, setSentBanner] = useState("");
  const [calendarStatus, setCalendarStatus] = useState(null);
  const [bookingBusyId, setBookingBusyId] = useState("");
  const loadSeq = useRef(0);

  function loadPrimary(reset) {
    const seq = ++loadSeq.current;
    if (reset) {
      setLoading(true);
      setLoadError("");
      setReplies([]);
    }
    api
      .get(`/api/inbox?campaign_id=${id}`)
      .then((res) => {
        if (seq !== loadSeq.current) return;
        const list = Array.isArray(res) ? res : res?.items || [];
        setReplies(list);
        setLoadError("");
      })
      .catch(() => {
        if (seq !== loadSeq.current) return;
        if (reset) setReplies([]);
        setLoadError("Could not load replies. Refresh the page and try again.");
      })
      .finally(() => {
        if (seq !== loadSeq.current) return;
        setLoading(false);
      });
  }

  function loadOthers() {
    api
      .get(`/api/inbox/others`)
      .then((res) => setOthers(Array.isArray(res) ? res : res?.items || []))
      .catch(() => setOthers([]));
  }

  function loadAll() {
    loadPrimary(true);
    loadOthers();
    api
      .get("/api/calendar/status")
      .then(setCalendarStatus)
      .catch(() => setCalendarStatus({ connected: false }));
  }
  useEffect(loadAll, [id]);

  async function connectCalendar() {
    setErr("");
    try {
      const res = await api.post("/api/calendar/connect/start", {
        redirect_uri: `${window.location.origin}/api/calendar/connect/callback`,
      });
      if (res.authorization_url) window.location.href = res.authorization_url;
    } catch (e) {
      setErr(e.message || "Could not start Google Calendar connect");
    }
  }

  async function bookMeeting(replyId) {
    setErr("");
    setSentBanner("");
    setBookingBusyId(replyId);
    try {
      const res = await api.post(`/api/inbox/${replyId}/book-meeting`, {
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York",
      });
      const meet = res.meet_link || res.html_link || "";
      setSentBanner(
        res.already_booked
          ? `Meeting already on Google Calendar${meet ? `: ${meet}` : "."}`
          : `Booked on Google Calendar${meet ? ` · ${meet}` : ""} — invite emailed to prospect.`
      );
      loadPrimary();
      api.get("/api/calendar/status").then(setCalendarStatus).catch(() => {});
    } catch (e) {
      const msg = e.message || "Booking failed";
      if (/not connected|Calendar scopes|re-consent|409/i.test(msg)) {
        setErr("Connect Google Calendar to book native meetings, then try again.");
      } else {
        setErr(msg);
      }
    } finally {
      setBookingBusyId("");
    }
  }

  async function act(replyId, action) {
    setErr("");
    setSentBanner("");
    try {
      await api.post(`/api/inbox/${replyId}/${action}`, {});
      const done = {
        approve: "Reply sent.",
        "regenerate-draft": "Draft regenerated from this reply.",
        discard: "Reply discarded.",
      };
      setSentBanner(done[action] || "Action completed.");
      loadPrimary();
    } catch (e) {
      setErr(e.message || `Could not complete ${action}. Nothing was marked sent.`);
    }
  }

  const visibleReplies = replies;

  return (
    <div>
      <div className="page-head">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <PulseDot size={10} color="#D86B23" />
            <HeaderTag variant={3} text="INBOX · EMAIL" />
          </div>
          <h1 style={{ marginTop: 6 }}>Email inbox</h1>
        </div>
        <Link className="btn" to={`/campaigns/${id}`}>
          ← Campaign
        </Link>
      </div>
      {loadError && replies.length > 0 && <div className="error">{loadError}</div>}
      {err && <div className="error">{err}</div>}
      {sentBanner && <div className="notice" style={{ marginBottom: 14 }}>{sentBanner}</div>}

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12, marginBottom: 16 }}>
        <div className="gb-tabs" style={{ marginBottom: 0, borderBottom: "none", paddingBottom: 0 }}>
          <button
            type="button"
            className={`gb-tab ${folder === "primary" ? "active" : ""}`}
            onClick={() => setFolder("primary")}
          >
            Primary Threads ({loading ? "…" : replies.length})
          </button>
          <button
            type="button"
            className={`gb-tab ${folder === "others" ? "active" : ""}`}
            onClick={() => setFolder("others")}
          >
            Untracked / Forwards ({others.length})
          </button>
        </div>

      </div>

      {folder === "primary" && (
        <PrimaryFolder
          campaignId={id}
          loading={loading}
          loadError={loadError}
          replies={visibleReplies}
          act={act}
          calendarStatus={calendarStatus}
          onConnectCalendar={connectCalendar}
          onBookMeeting={bookMeeting}
          bookingBusyId={bookingBusyId}
        />
      )}
      {folder === "others" && (
        <OthersFolder campaignId={id} others={others} onChange={loadOthers} setErr={setErr} />
      )}
    </div>
  );
}

function PrimaryFolder({ campaignId, loading, loadError, replies, act, calendarStatus, onConnectCalendar, onBookMeeting, bookingBusyId }) {
  if (loading) {
    return <p className="muted">Loading replies…</p>;
  }
  if (loadError && replies.length === 0) {
    return <div className="error">Could not load replies. Refresh the page and try again.</div>;
  }
  if (replies.length === 0) {
    return (
      <p className="muted">
        No replies yet. <Link to="/operations/mailboxes">Connect a mailbox</Link>,{" "}
        <Link to={`/campaigns/${campaignId}`}>approve a send</Link>, then wait for a real reply.
        This inbox stays empty until someone actually writes back.
      </p>
    );
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {replies.map((r) => {
        const channel = r.channel && r.channel !== "LinkedIn" ? r.channel : "Email";
        const isInterested =
          r.interested !== undefined
            ? r.interested
            : (r.classification || "").toLowerCase() === "interested";
        const reasoning = (r.interested_reasoning || "").trim();
        const aiDraft = (r.ai_generated_reply || r.suggested_reply || "").trim();
        const storedBubbles = Array.isArray(r.bubbles) ? r.bubbles.filter((b) => (b?.text || "").trim()) : [];
        const snippetParts = (r.snippet || "")
          .split(/(?<=[.?!])\s+/)
          .map((part) => part.trim())
          .filter(Boolean);
        const bubbles =
          storedBubbles.length > 0
            ? storedBubbles
            : snippetParts.map((part) => ({
                sender: "prospect",
                text: part,
                time: r.received_at || "time not recorded",
              }));

        return (
          <div className="card reply" key={r.id} style={{ position: "relative", padding: 20 }}>
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div
              className="reply-head"
              style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                {/* Channel Badge: Email / LinkedIn */}
                <span
                  style={{
                    fontFamily: "var(--gb-font-mono)",
                    fontSize: 11,
                    fontWeight: 700,
                    padding: "3px 9px",
                    background: channel === "LinkedIn" ? "#E8F3FF" : "#FFF3ED",
                    color: channel === "LinkedIn" ? "#0A66C2" : "#FA651E",
                    border: `1px solid ${channel === "LinkedIn" ? "#0A66C2" : "#FA651E"}`,
                  }}
                >
                  {channel === "LinkedIn" ? "in LinkedIn" : "📧 Email"}
                </span>

                {/* AI Interested Badge */}
                {isInterested && (
                  <GradientPill variant="mint">★ Interested</GradientPill>
                )}
                <span className={`pill pill-${r.classification}`}>{r.classification}</span>
                <span className={`pill pill-${r.status}`}>{r.status}</span>
                <strong>{r.prospect_name || r.prospect_email}</strong>
                {r.prospect_company && <span className="muted">· {r.prospect_company}</span>}
              </div>

              <span style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, color: "#888" }}>
                {r.prospect_email}
              </span>
            </div>

            <div
              style={{
                marginTop: 10,
                padding: "8px 12px",
                background: "#FAFAFA",
                borderLeft: `3px solid ${reasoning ? "#169B52" : "#C4C4C4"}`,
                fontSize: 12,
                color: "#333",
              }}
            >
              <strong style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, color: reasoning ? "#169B52" : "#666" }}>
                Classifier reason:{" "}
              </strong>
              {reasoning || "No classifier reason stored for this reply."}
            </div>

            {/* Multi-Bubble LinkedIn / Email Chat View */}
            <div
              style={{
                marginTop: 12,
                padding: 14,
                background: "#F5F4F3",
                border: "1px solid #EAEAEA",
                display: "flex",
                flexDirection: "column",
                gap: 8,
              }}
            >
              <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 10, color: "#777" }}>
                {channel === "LinkedIn" ? "MULTI-BUBBLE LINKEDIN CONVERSATION VIEW" : "THREAD MESSAGE HISTORY"}
              </div>
              {bubbles.length === 0 && (
                <div style={{ fontSize: 12.5, color: "#555" }}>No message text stored for this reply.</div>
              )}
              {bubbles.map((b, bIdx) => {
                const isAgent = b.sender === "agent";
                return (
                  <div
                    key={bIdx}
                    style={{
                      alignSelf: isAgent ? "flex-end" : "flex-start",
                      maxWidth: "78%",
                      padding: "8px 12px",
                      borderRadius: 10,
                      background: isAgent ? "#141414" : "#FFFFFF",
                      color: isAgent ? "#FFFFFF" : "#0A0A0A",
                      border: "1px solid rgba(0,0,0,0.1)",
                      fontSize: 12.5,
                    }}
                  >
                    <div>{b.text}</div>
                    <div
                      style={{
                        fontSize: 9.5,
                        fontFamily: "var(--gb-font-mono)",
                        opacity: 0.7,
                        marginTop: 3,
                        textAlign: "right",
                      }}
                    >
                      {isAgent ? "Attainly Agent" : r.prospect_name || "Prospect"} · {b.time}
                    </div>
                  </div>
                );
              })}
            </div>

            <div
              className="suggested"
              style={{
                marginTop: 12,
                padding: 12,
                background: aiDraft ? "#FFFBF9" : "#FAFAFA",
                border: "1px solid rgba(0,0,0,0.08)",
              }}
            >
              <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, fontWeight: 700, color: "#555" }}>
                Suggested reply
              </div>
              <p style={{ margin: "6px 0 0", fontSize: 13 }}>
                {aiDraft || "No draft yet. Regenerate to write one from this reply, or leave it blank."}
              </p>
            </div>

            <div className="actions" style={{ marginTop: 12, display: "flex", gap: 8 }}>
              <button
                className="gb-dark-btn"
                disabled={!aiDraft}
                title={aiDraft ? "Send the stored draft" : "No draft to send"}
                onClick={() => act(r.id, "approve")}
              >
                <CornerBrackets variant="all" size={5} color="#FA651E" offset={-1} />
                Send draft
              </button>
              <button className="btn small" onClick={() => act(r.id, "regenerate-draft")}>
                Regenerate draft
              </button>
              {isInterested && !r.gcal_event_id && (
                calendarStatus?.connected ? (
                  <button
                    className="btn small primary"
                    disabled={bookingBusyId === r.id}
                    onClick={() => onBookMeeting(r.id)}
                  >
                    {bookingBusyId === r.id ? "Booking…" : "Book on Google Calendar"}
                  </button>
                ) : (
                  <button className="btn small" onClick={onConnectCalendar}>
                    Connect Google Calendar to Book
                  </button>
                )
              )}
              {r.gcal_event_id && (
                <a
                  className="btn small"
                  href={r.gcal_html_link || r.meet_link || "#"}
                  target="_blank"
                  rel="noreferrer"
                >
                  {r.meet_link ? "Open Meet Link" : "View Calendar Event"}
                </a>
              )}
              <button className="btn small" onClick={() => act(r.id, "discard")}>
                Discard
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function OthersFolder({ campaignId, others, onChange, setErr }) {
  const [attaching, setAttaching] = useState(null);

  async function ignore(orphanId) {
    setErr("");
    try {
      await api.post(`/api/inbox/others/${orphanId}/ignore`, {});
      onChange();
    } catch (e) {
      setErr(e.message);
    }
  }

  if (others.length === 0) {
    return (
      <p className="muted">
        No untracked replies. Forwarded emails and replies from unknown addresses land here.
      </p>
    );
  }

  return (
    <>
      <p className="muted small">
        These replies came from addresses that don't match any known lead (forwards, colleagues,
        personal emails). Attach one to its original lead to fold it into the sequence.
      </p>
      {others.map((o) => (
        <div className="card reply" key={o.id}>
          <div className="reply-head">
            <span className="pill pill-new">untracked</span>
            <strong>{o.from_name || o.from_email}</strong>
            <span className="muted">· {o.from_email}</span>
          </div>
          {o.subject && <div className="muted small">{o.subject}</div>}
          <blockquote>{o.snippet || "(no preview)"}</blockquote>
          <div className="actions">
            <button className="btn small primary" onClick={() => setAttaching(o.id)}>
              Attach lead
            </button>
            <button className="btn small" onClick={() => ignore(o.id)}>Ignore</button>
          </div>
          {attaching === o.id && (
            <AttachPicker
              campaignId={campaignId}
              orphanId={o.id}
              onDone={() => { setAttaching(null); onChange(); }}
              onCancel={() => setAttaching(null)}
              setErr={setErr}
            />
          )}
        </div>
      ))}
    </>
  );
}

function AttachPicker({ campaignId, orphanId, onDone, onCancel, setErr }) {
  const [leads, setLeads] = useState([]);
  const [q, setQ] = useState("");

  useEffect(() => {
    api
      .get(`/api/contacts?campaign_id=${campaignId}&limit=200`)
      .then((data) => setLeads(data.data || []))
      .catch((e) => setErr(e.message));
  }, [campaignId, setErr]);

  const filtered = leads.filter(
    (l) =>
      (l.email || "").toLowerCase().includes(q.toLowerCase()) ||
      (l.full_name || "").toLowerCase().includes(q.toLowerCase()) ||
      (l.company || "").toLowerCase().includes(q.toLowerCase())
  );

  async function attach(prospectId) {
    setErr("");
    try {
      await api.post(`/api/inbox/others/${orphanId}/attach`, { prospect_id: prospectId });
      onDone();
    } catch (e) {
      setErr(e.message);
    }
  }

  return (
    <div className="attach-picker">
      <div className="attach-head">
        <strong>Attach to lead</strong>
        <button className="btn small" onClick={onCancel}>Cancel</button>
      </div>
      <input
        className="attach-search"
        placeholder="Search leads by email, name, company…"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        autoFocus
      />
      <div className="attach-list">
        {filtered.length === 0 && <div className="muted small">No matching leads.</div>}
        {filtered.slice(0, 20).map((l) => (
          <button key={l.id} className="attach-row" onClick={() => attach(l.id)}>
            <span>{l.email}</span>
            <span className="muted small">{l.full_name || ""} {l.company ? `· ${l.company}` : ""}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
