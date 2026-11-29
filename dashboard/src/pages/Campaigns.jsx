import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client.js";
import {
  CornerBrackets,
  PulseDot,
  HeaderTag,
  GradientPill,
  CoralExpandButton,
} from "../components/gojiberry/index.js";

function money(cents) {
  return `$${((cents || 0) / 100).toLocaleString(undefined, { minimumFractionDigits: 2 })}`;
}

export default function Campaigns() {
  const navigate = useNavigate();
  const [campaigns, setCampaigns] = useState([]);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({
    customer_name: "",
    offer: "",
    icp_description: "",
    client_cure: "",
    allowed_signal_types: "funding_round, hiring_surge, job_change, tech_adoption",
    booking_url: "",
    monthly_meeting_target: 20,
    price_per_outcome_cents: 50000,
    monthly_budget_cents: 200000,
    hitl_threshold: 50,
    personalize_enabled: true,
    subject_template: "",
    body_template: "",
    agent_mode: "copilot",
  });
  const [extractedIcp, setExtractedIcp] = useState(null);
  const [err, setErr] = useState("");
  const [websiteUrl, setWebsiteUrl] = useState("");
  const [noWebsite, setNoWebsite] = useState(false);
  const [sells, setSells] = useState("");
  const [buyersWho, setBuyersWho] = useState("");
  const [market, setMarket] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [autofilling, setAutofilling] = useState(false);
  const [autofillNote, setAutofillNote] = useState("");
  const [usage, setUsage] = useState(null);

  async function autofillFromWebsite() {
    const url = noWebsite ? "" : websiteUrl.trim();
    if (!url && !(sells.trim() || buyersWho.trim() || market.trim())) {
      setErr("Paste a website, or describe what you sell.");
      return;
    }
    setAutofilling(true);
    setAutofillNote("");
    setErr("");
    try {
      const d = await api.post("/api/onboarding/analyze-website", {
        url,
        sells: sells.trim(),
        buyers: buyersWho.trim(),
        market: market.trim(),
      });
      setForm((f) => ({
        ...f,
        customer_name: d.company_name || f.customer_name,
        offer: d.offer || f.offer,
        icp_description: d.icp_description || f.icp_description,
        client_cure: d.client_cure || f.client_cure,
        allowed_signal_types: (d.suggested_signal_types || []).join(", ") || f.allowed_signal_types,
        subject_template: d.subject_template || f.subject_template,
        body_template: d.body_template || f.body_template,
      }));
      const rec = Array.isArray(d.recommended_signals) ? d.recommended_signals : [];
      const jobTitles = [
        ...(Array.isArray(d.job_titles) ? d.job_titles : Array.isArray(d.target_job_titles) ? d.target_job_titles : []),
        ...(Array.isArray(d.adjacent_job_titles) ? d.adjacent_job_titles : Array.isArray(d.adjacentJobTitles) ? d.adjacentJobTitles : []),
      ].filter((title, index, all) => title && all.indexOf(title) === index);
      setExtractedIcp({
        target_job_titles: jobTitles,
        target_industries: Array.isArray(d.target_industries) ? d.target_industries : [],
        target_company_sizes: Array.isArray(d.target_company_sizes) ? d.target_company_sizes : [],
        target_locations: Array.isArray(d.target_locations) ? d.target_locations : [],
        search_keywords: Array.isArray(d.search_keywords) ? d.search_keywords : [],
        signals: rec.map((s) => s.type || s.label).filter(Boolean),
        status: d.status || "",
        need_more_input: d.need_more_input || "",
      });
      setReviewed(true);
      setAutofillNote(
        d.status === "low_evidence"
          ? (d.need_more_input || "Not enough to name buyers yet. Edit the rows below, then launch.")
          : "Review who you sell to, then launch. Nothing is emailed until you approve a draft."
      );
    } catch (e) {
      setErr(e.message);
    } finally {
      setAutofilling(false);
    }
  }

  function load() {
    api.get("/api/campaigns").then(setCampaigns).catch((e) => setErr(e.message));
    api.get("/api/billing/usage").then(setUsage).catch(() => setUsage(null));
  }
  useEffect(load, []);

  const atCampaignCap =
    usage && usage.usage && usage.usage.campaigns >= usage.usage.campaigns_limit;

  async function create(e) {
    e.preventDefault();
    setErr("");
    if (atCampaignCap) {
      setErr(
        `Plan '${usage.plan}' allows ${usage.usage.campaigns_limit} campaign(s). Upgrade or archive one first.`
      );
      return;
    }
    try {
      const payload = {
        ...form,
        hitl_threshold: form.agent_mode === "copilot" ? 30 : 85,
        allowed_signal_types: form.allowed_signal_types
          .split(",")
          .map((value) => value.trim())
          .filter(Boolean),
        target_job_titles: extractedIcp?.target_job_titles || [],
        target_industries: extractedIcp?.target_industries || [],
        target_company_sizes: extractedIcp?.target_company_sizes || [],
        target_locations: extractedIcp?.target_locations || [],
        search_keywords: extractedIcp?.search_keywords || [],
        source_website: websiteUrl.trim() || undefined,
        auto_discover_people: true,
        discovery_cap: 20,
        reply_mode: form.agent_mode === "full_auto" ? "auto" : "hitl",
        sequence: [
          { kind: "EMAIL", channel: "email", wait_days: 0, label: "Email" },
        ],
      };
      const created = await api.post("/api/campaigns", payload);
      setShowForm(false);
      setForm({ ...form, customer_name: "", offer: "", icp_description: "", client_cure: "" });
      if (created?.id) {
        navigate(`/campaigns/${created.id}/contacts`);
        return;
      }
      load();
    } catch (e) {
      setErr(e.message);
    }
  }

  function upd(k, isNum) {
    return (e) => setForm({ ...form, [k]: isNum ? Number(e.target.value) : e.target.value });
  }

  async function remove(c) {
    const ok = window.confirm(
      `Remove campaign "${c.customer_name}"? It will be cancelled and removed from this list. ` +
        `Sent history and outcomes are preserved for audit.`
    );
    if (!ok) return;
    setErr("");
    // Optimistic removal, then reconcile with the server.
    setCampaigns((list) => list.filter((x) => x.id !== c.id));
    try {
      await api.del(`/api/campaigns/${c.id}`);
    } catch (e) {
      setErr(e.message);
    } finally {
      load();
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <HeaderTag variant={3} text="AI OUTBOUND AGENTS" />
          <h1 style={{ marginTop: 6 }}>Campaigns</h1>
        </div>
        <CoralExpandButton
          size="sm"
          onClick={() => {
            if (!showForm && atCampaignCap) {
              setErr(
                `Plan '${usage.plan}' allows ${usage.usage.campaigns_limit} campaign(s). Upgrade on Billing or archive one first.`
              );
              return;
            }
            setErr("");
            navigate("/explore");
            return;
          }}
        >
          {showForm ? "Cancel" : "+ New campaign"}
        </CoralExpandButton>
      </div>
      {err && <div className="error">{err}</div>}
      {atCampaignCap && !showForm && (
        <div className="notice" style={{ marginBottom: 12 }}>
          Campaign limit reached ({usage.usage.campaigns}/{usage.usage.campaigns_limit} on{" "}
          {usage.plan}).{" "}
          <Link to="/billing">View plan</Link>
        </div>
      )}

      {showForm && !atCampaignCap && (
        <form className="card form" onSubmit={create} style={{ position: "relative" }}>
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <div className="autofill" style={{ background: "#F5F4F3", padding: 16, border: "var(--gb-hairline)", marginBottom: 16 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <PulseDot size={10} />
              <strong style={{ fontSize: 13.5 }}>Find buyers</strong>
            </div>
            {!noWebsite && (
              <input
                value={websiteUrl}
                onChange={(e) => setWebsiteUrl(e.target.value)}
                placeholder="Paste your website, e.g. yourcompany.com"
                style={{ width: "100%", marginTop: 0, background: "#FFF" }}
              />
            )}
            {noWebsite && (
              <div>
                <label>What do you sell?<textarea rows="2" value={sells} onChange={(e) => setSells(e.target.value)} /></label>
                <label>Who buys it?<textarea rows="2" value={buyersWho} onChange={(e) => setBuyersWho(e.target.value)} /></label>
                <label>Which market?<input value={market} onChange={(e) => setMarket(e.target.value)} placeholder="Country, city, or industry" /></label>
              </div>
            )}
            <div style={{ display: "flex", gap: 12, alignItems: "center", marginTop: 10 }}>
              <button type="button" className="gb-dark-btn" disabled={autofilling} onClick={autofillFromWebsite}>
                {autofilling ? "Reading…" : "Find my leads"}
              </button>
              <button
                type="button"
                className="btn small"
                onClick={() => {
                  setNoWebsite((v) => !v);
                  setReviewed(false);
                }}
              >
                {noWebsite ? "I have a website" : "I don't have a website"}
              </button>
            </div>
            {autofillNote && <p className="notice">{autofillNote}</p>}
          </div>

          {reviewed && (
            <>
              <label>
                Campaign name
                <input value={form.customer_name} onChange={upd("customer_name")} required />
              </label>
              <label>What you sell<textarea rows="2" value={form.offer} onChange={upd("offer")} required /></label>
              <label>Who buys<textarea rows="2" value={form.icp_description} onChange={upd("icp_description")} required /></label>
              <label>
                Titles
                <input
                  value={(extractedIcp?.target_job_titles || []).join(", ")}
                  onChange={(e) => setExtractedIcp((prev) => ({
                    ...(prev || {}),
                    target_job_titles: e.target.value.split(",").map((v) => v.trim()).filter(Boolean),
                  }))}
                />
              </label>
              <label>
                Where
                <input
                  value={(extractedIcp?.target_locations || []).join(", ")}
                  onChange={(e) => setExtractedIcp((prev) => ({
                    ...(prev || {}),
                    target_locations: e.target.value.split(",").map((v) => v.trim()).filter(Boolean),
                  }))}
                />
              </label>
              <p className="muted small">Launch searches for these buyers. You approve every email before it sends.</p>
              <button className="btn primary">Launch</button>
            </>
          )}

          <details style={{ marginTop: 14 }}>
            <summary>Advanced</summary>
            <label>Client cure<textarea rows="2" value={form.client_cure} onChange={upd("client_cure")} /></label>
            <label>First email subject<input value={form.subject_template} onChange={upd("subject_template")} /></label>
            <label>First email body<textarea rows="3" value={form.body_template} onChange={upd("body_template")} /></label>
            <label>Booking URL<input value={form.booking_url} onChange={upd("booking_url")} placeholder="https://cal.com/you" /></label>
            <label>Allowed signal types<input value={form.allowed_signal_types} onChange={upd("allowed_signal_types")} /></label>
          </details>
        </form>
      )}

      <table className="data">
        <thead>
          <tr>
            <th>Name</th>
            <th>Mode</th>
            <th>Channels</th>
            <th>Status</th>
            <th className="num">Qualified</th>
            <th className="num">Revenue</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {campaigns.map((c) => {
            const channels = c.linkedin_paused
              ? ["Needs email step"]
              : (Array.isArray(c.channels) && c.channels.length
                ? c.channels.filter((ch) => ch !== "LinkedIn")
                : ["Email"]);
            const mode = c.execution_mode || "AI Copilot";
            return (
            <tr key={c.id}>
              <td>
                <Link to={`/campaigns/${c.id}`} style={{ fontWeight: 700, color: "#0A0A0A" }}>
                  {c.customer_name}
                </Link>
              </td>
              <td>
                <GradientPill variant="yellow">{mode}</GradientPill>
              </td>
              <td>
                <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                  {channels.map((ch) => (
                    <GradientPill key={ch} variant={ch === "Needs email step" ? "yellow" : "mint"}>
                      {ch}
                    </GradientPill>
                  ))}
                </div>
              </td>
              <td><span className={`pill pill-${c.status}`}>{c.status}</span></td>
              <td className="num">{c.pnl?.qualified_count ?? 0}</td>
              <td className="num">{money(c.pnl?.revenue_cents)}</td>
              <td style={{ whiteSpace: "nowrap" }}>
                <Link to={`/campaigns/${c.id}`}>open →</Link>
                <button
                  type="button"
                  className="btn small"
                  onClick={() => remove(c)}
                  title="Remove this campaign from the list"
                  style={{ marginLeft: 10, color: "#B42318", borderColor: "#F0C6C0" }}
                >
                  Delete
                </button>
              </td>
            </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
