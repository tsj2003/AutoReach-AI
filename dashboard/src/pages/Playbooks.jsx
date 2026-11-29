import React, { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client.js";
import {
  AttainlyLogo,
  CornerBrackets,
  PulseDot,
  HeaderTag,
  GradientPill,
} from "../components/gojiberry/index.js";

const FREE_TOOLS_5 = [
  {
    id: "sales-nav-boolean",
    endpoint: "/api/free-tools/sales-nav-boolean",
    tag: "TOOL 01 / 05",
    title: "Sales Navigator Filters + Boolean Search Builder",
    subtitle: "Convert your ICP description into copy-paste LinkedIn Sales Navigator Boolean strings & filter sets.",
    fields: [
      { key: "target_role", label: "Target Roles / Titles", defaultVal: "VP of Sales, Head of Growth, Chief Revenue Officer" },
      { key: "exclude_role", label: "Exclude Titles / Keywords", defaultVal: "Intern, Assistant, Consultant, Agency" },
      { key: "industry", label: "Target Industry & Headcount", defaultVal: "B2B SaaS, Computer Software (51-200 employees)" },
    ],
  },
  {
    id: "icp-generator",
    endpoint: "/api/free-tools/icp-generator",
    tag: "TOOL 02 / 05",
    title: "B2B ICP Generator",
    subtitle: "Generate a complete 5-criteria Ideal Customer Profile matrix, disqualifiers, and buying triggers from your product offer.",
    fields: [
      { key: "company_url", label: "Your Website URL", defaultVal: "https://attainly.ai" },
      { key: "product_offer", label: "What does your product do?", defaultVal: "" },
    ],
  },
  {
    id: "subject-lines",
    endpoint: "/api/free-tools/subject-lines",
    tag: "TOOL 03 / 05",
    title: "Cold Email Subject Line Generator",
    subtitle: "Generate high-open-rate, zero-spam-word cold email subject lines anchored to live buying signals.",
    fields: [
      { key: "buyer_persona", label: "Target Buyer Persona", defaultVal: "VP of Sales at Series A B2B SaaS" },
      { key: "buying_signal", label: "Detected Buying Signal", defaultVal: "" },
    ],
  },
  {
    id: "buyer-persona",
    endpoint: "/api/free-tools/buyer-persona",
    tag: "TOOL 04 / 05",
    title: "Buyer Persona Generator",
    subtitle: "Map KPIs, daily friction, objections, and buying committee dynamics for your target decision-maker.",
    fields: [
      { key: "job_title", label: "Decision-Maker Job Title", defaultVal: "Head of Revenue Operations" },
      { key: "company_type", label: "Company Stage & Vertical", defaultVal: "Mid-Market B2B SaaS (100-500 employees)" },
    ],
  },
  {
    id: "message-analyser",
    endpoint: "/api/free-tools/message-analyser",
    tag: "TOOL 05 / 05",
    title: "Outreach Message Analyser",
    subtitle: "Score any cold email or LinkedIn DM for spam triggers, reading grade, signal relevance, and CTA friction.",
    fields: [
      {
        key: "message_text",
        label: "Paste Cold Email or LinkedIn Message",
        defaultVal: "",
      },
    ],
  },
];

function buildFallbackOutput() {
  return {
    status: "unavailable",
    message: "The generator did not return a result. No people, open rates, or inbox placement were filled in.",
  };
}

export default function Playbooks() {
  const [selectedToolId, setSelectedToolId] = useState(FREE_TOOLS_5[0].id);
  const [inputsByTool, setInputsByTool] = useState(() => {
    const init = {};
    for (const t of FREE_TOOLS_5) {
      init[t.id] = {};
      for (const f of t.fields) {
        init[t.id][f.key] = f.defaultVal;
      }
    }
    return init;
  });
  const [resultsByTool, setResultsByTool] = useState({});
  const [busy, setBusy] = useState(false);

  const activeTool = FREE_TOOLS_5.find((t) => t.id === selectedToolId) || FREE_TOOLS_5[0];
  const currentInputs = inputsByTool[activeTool.id] || {};
  const currentResult = resultsByTool[activeTool.id];

  function updateField(key, val) {
    setInputsByTool((prev) => ({
      ...prev,
      [activeTool.id]: {
        ...(prev[activeTool.id] || {}),
        [key]: val,
      },
    }));
  }

  async function runGenerator(e) {
    if (e) e.preventDefault();
    setBusy(true);
    try {
      const res = await api.post(activeTool.endpoint, currentInputs);
      setResultsByTool((prev) => ({
        ...prev,
        [activeTool.id]: res,
      }));
    } catch (_) {
      setResultsByTool((prev) => ({
        ...prev,
        [activeTool.id]: buildFallbackOutput(activeTool.id, currentInputs),
      }));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 1120, margin: "0 auto", padding: "24px 20px 64px" }}>
      {/* Top Bar so Playbooks works both standalone from Landing and inside Cockpit */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          paddingBottom: 18,
          marginBottom: 24,
          borderBottom: "1px solid #EAEAEA",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
          <Link to="/landing" style={{ textDecoration: "none" }}>
            <AttainlyLogo size={24} text="Attainly" subText="PLAYBOOKS" />
          </Link>
          <GradientPill variant="peach">5 Free AI Outbound Generators</GradientPill>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <Link to="/landing" className="btn small">
            ← Landing Page
          </Link>
          <Link to="/campaigns" className="gb-dark-btn" style={{ padding: "7px 14px", fontSize: 12.5 }}>
            Launch Full Agent →
          </Link>
        </div>
      </div>

      <div className="page-head" style={{ marginBottom: 18 }}>
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <PulseDot size={10} color="#D86B23" />
            <HeaderTag variant={3} text="GOJIBERRY FREE AI LEAD-MAGNET GENERATORS" />
          </div>
          <h1 style={{ marginTop: 6 }}>Outbound Playbooks &amp; AI Generators</h1>
          <p className="muted">
            All 5 interactive Attainly AI generators wired to <code>/api/free-tools/*</code>.
          </p>
        </div>
      </div>

      {/* 5-Tool Selector Tabs */}
      <div className="gb-tabs">
        {FREE_TOOLS_5.map((t, idx) => (
          <button
            key={t.id}
            type="button"
            className={`gb-tab ${selectedToolId === t.id ? "active" : ""}`}
            onClick={() => {
              setSelectedToolId(t.id);
              if (!resultsByTool[t.id]) {
                setResultsByTool((prev) => ({ ...prev }));
              }
            }}
          >
            <span style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, opacity: 0.75 }}>0{idx + 1}</span>
            <span>{t.title}</span>
          </button>
        ))}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.15fr", gap: 20, alignItems: "start" }}>
        {/* Left Input Card */}
        <form className="card" onSubmit={runGenerator} style={{ position: "relative", margin: 0, padding: 24 }}>
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <HeaderTag variant={1} text={activeTool.tag} />
          <h2 style={{ fontSize: 20, margin: "8px 0 6px" }}>{activeTool.title}</h2>
          <p className="muted small" style={{ marginBottom: 16 }}>
            {activeTool.subtitle}
          </p>

          <div style={{ display: "flex", flexDirection: "column", gap: 12, marginBottom: 18 }}>
            {activeTool.fields.map((f) => (
              <label key={f.key} style={{ fontSize: 12.5, fontWeight: 600 }}>
                {f.label}
                <textarea
                  rows={f.key === "message_text" ? 5 : 2}
                  value={currentInputs[f.key] ?? ""}
                  onChange={(e) => updateField(f.key, e.target.value)}
                  style={{ width: "100%", marginTop: 4, padding: 10 }}
                />
              </label>
            ))}
          </div>

          <button type="submit" className="gb-dark-btn" disabled={busy} style={{ width: "100%" }}>
            <CornerBrackets variant="all" size={6} color="#FA651E" offset={-1} />
            {busy ? "Generating with AI…" : `Run ${activeTool.title} →`}
          </button>
        </form>

        {/* Right Output Card */}
        <div className="card" style={{ position: "relative", margin: 0, padding: 24 }}>
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <HeaderTag variant={3} text="GENERATED AI PLAYBOOK OUTPUT" />
            <GradientPill variant="mint">Endpoint: {activeTool.endpoint}</GradientPill>
          </div>

          {currentResult ? (
            <pre
              style={{
                background: "#FAFAFA",
                border: "1px solid #EAEAEA",
                padding: 16,
                fontFamily: "var(--gb-font-mono)",
                fontSize: 12,
                lineHeight: 1.55,
                whiteSpace: "pre-wrap",
                margin: 0,
              }}
            >
              {JSON.stringify(currentResult, null, 2)}
            </pre>
          ) : (
            <p className="muted">Click the generator button to synthesize your playbook.</p>
          )}
        </div>
      </div>
    </div>
  );
}
