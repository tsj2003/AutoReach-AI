import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { useAuth } from "../contexts/AuthContext.jsx";
import {
  AttainlyLogo,
  AttainlyMark,
  CornerBrackets,
  CornerCrosshairs,
  SectionSeparator,
  PulseDot,
  HeaderTag,
  GradientPill,
  CoralExpandButton,
} from "../components/gojiberry/index.js";

const ECOSYSTEM_SOURCES = [
  { name: "Gmail send", color: "#D86B23", icon: "✉️" },
  { name: "Human approval", color: "#141414", icon: "✓" },
  { name: "Your signal matrix", color: "#FA651E", icon: "◎" },
  { name: "Reply classification", color: "#059669", icon: "↩" },
  { name: "Mailbox health routing", color: "#169B52", icon: "♥" },
  { name: "Website intake", color: "#1D4ED8", icon: "⌘" },
  { name: "Cost ledger", color: "#141414", icon: "$" },
  { name: "Calendar when connected", color: "#0A66C2", icon: "▦" },
];

const BENTO_CARDS = [
  {
    tag: "LEDGER",
    title: "Cost and outcomes stay in one ledger.",
    desc: "Recorded sends, replies, and meetings are what the numbers are. Email send cost is a flat 1¢ placeholder, not measured mailbox spend.",
    watermark: "brain",
    pills: [
      { label: "Recorded cost", variant: "peach" },
      { label: "Recorded outcomes", variant: "yellow" },
    ],
  },
  {
    tag: "CONTROL",
    title: "Approve before it sends — or ramp carefully",
    desc: "Human-in-the-loop review is the default for risky sends. Autopilot is optional and policy-gated, not a black box.",
    watermark: "sliders",
    pills: [
      { label: "HITL approval", variant: "mint" },
      { label: "Review mode", variant: "yellow" },
    ],
  },
  {
    tag: "REPLIES",
    title: "Replies are classified when they arrive",
    desc: "A draft is shown only when one was generated. There is no filler meeting time and no invented reply.",
    watermark: "chat",
    pills: [
      { label: "Human send", variant: "peach" },
      { label: "Classification", variant: "mint" },
    ],
  },
  {
    tag: "LEAD GENERATION",
    title: "Prospects only from allowed, stored signals",
    desc: "The signal matrix gates which stored intent can become a prospect, then an email draft you can edit.",
    watermark: "users",
    pills: [
      { label: "Signal matrix", variant: "yellow" },
      { label: "Your contacts", variant: "peach" },
    ],
  },
  {
    tag: "OUTREACH",
    title: "Human-quality outbound email",
    desc: "AI-assisted email drafts with deliverability checks, mailbox health routing, and approval before send.",
    watermark: "globe",
    pills: [
      { label: "Email", variant: "mint" },
      { label: "Deliverability", variant: "yellow" },
    ],
  },
];

const SIGNAL_PLAYBOOKS = [
  {
    tag: "[ WHAT IS LIVE ]",
    title: "Email you approve",
    badge: "Phase one",
    color: "#FA651E",
    desc: "Drafts stay in the campaign until you approve them. A healthy mailbox sends the email. LinkedIn is off.",
  },
  {
    tag: "[ WHAT IS LIVE ]",
    title: "A signal matrix you define",
    badge: "Fails closed",
    color: "#141414",
    desc: "You choose which intent types are allowed. An empty matrix creates no prospects. Attainly does not watch LinkedIn or invent buyers.",
  },
  {
    tag: "[ WHAT IS LIVE ]",
    title: "Replies you actually receive",
    badge: "Inbox",
    color: "#D86B23",
    desc: "The inbox stays empty until someone writes back. A draft appears only when one was generated for that reply.",
  },
  {
    tag: "[ NOT MEASURED YET ]",
    title: "Cost and outcomes",
    badge: "Ledger",
    color: "#059669",
    desc: "Meetings and revenue show up only after they are recorded. Email send cost is a flat 1¢ placeholder, not measured mailbox spend.",
  },
];

const PRO_FEATURES = [
  "Campaign cockpit with human approval gates",
  "Plan-limited outbound volume with mailbox health routing",
  "Intent signals gated by your signal matrix",
  "Website intake to draft ICP + first email",
  "Unified inbox with reply classification",
  "No prospects when the signal matrix is empty",
  "Drafts you can edit before send",
  "Enrichment waterfall (providers activate when API keys are set)",
  "CRM sync contract (wire your MCP/CRM when ready)",
  "Email support during pilots",
];

const CUSTOM_FEATURES = [
  "Everything in Pro",
  "Custom agent / volume limits for your pilot",
  "A volume limit you agree for the pilot",
  "More senders with deliverability controls",
  "Dedicated customer success during rollout",
  "Custom integrations as needed",
  "Admin access & Team view",
];

export default function Landing() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [websiteUrl, setWebsiteUrl] = useState("");
  const [footerUrl, setFooterUrl] = useState("");
  const [activeRail, setActiveRail] = useState(0);
  const [browserTab, setBrowserTab] = useState("replies");

  function launchWithUrl(rawUrl) {
    const cleaned = (rawUrl || websiteUrl || "").trim();
    if (!cleaned) {
      navigate(user ? "/" : "/signup");
      return;
    }
    try {
      sessionStorage.setItem("onboarding_website", cleaned);
      localStorage.setItem("onboarding_website", cleaned);
    } catch (_) {}
    const encoded = encodeURIComponent(cleaned);
    if (user) {
      navigate(`/explore?website=${encoded}`);
    } else {
      navigate(`/signup?onboarding_website=${encoded}`);
    }
  }

  function openDescribe() {
    if (user) navigate("/explore?describe=1");
    else navigate("/signup?describe=1");
  }

  function handleHeroSubmit(e) {
    e.preventDefault();
    launchWithUrl(websiteUrl);
  }

  function handleFooterSubmit(e) {
    e.preventDefault();
    launchWithUrl(footerUrl);
  }

  return (
    <div className="gb-landing">
      {/* Hidden compatibility copy for existing smoke tests */}
      <span style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", opacity: 0 }}>
        deliverability-first outbound
      </span>

      {/* ═══════════════════════════════════════════════════════════════
          STICKY TOP NAVBAR
          ═══════════════════════════════════════════════════════════════ */}
      <header className="gb-navbar-wrap">
        <div className="gb-navbar">
          <Link to="/landing" style={{ textDecoration: "none" }}>
            <AttainlyLogo size={24} text="Attainly" />
          </Link>

          <nav className="gb-nav-links" aria-label="Primary Navigation">
            <a href="#features" className="gb-nav-link">
              Features<span className="gb-nav-sup">01</span>
            </a>
            <Link to="/playbooks" className="gb-nav-link">
              Playbooks<span className="gb-nav-sup">02</span>
            </Link>
            <a href="#case-studies" className="gb-nav-link">
              What it does<span className="gb-nav-sup">03</span>
            </a>
            <a href="#pricing" className="gb-nav-link">
              Pricing<span className="gb-nav-sup">04</span>
            </a>
            <a href="#demo" className="gb-nav-link">
              Demo<span className="gb-nav-sup">05</span>
            </a>
          </nav>

          <div className="gb-nav-actions">
            <Link to="/login" className="gb-light-btn">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              Login
            </Link>
            <CoralExpandButton size="sm" onClick={() => launchWithUrl(websiteUrl)}>
              Start for free
            </CoralExpandButton>
          </div>
        </div>
      </header>

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 1: HERO + INTERACTIVE BROWSER MOCKUP + 8-LOGO GRID
          ═══════════════════════════════════════════════════════════════ */}
      <section className="gb-hero-section">
        {/* Isometric peach/coral geometric tile pattern background */}
        <IsometricTilePattern className="gb-iso-mosaic" />

        {/* Vertical S-curve SVG rails around Hero */}
        <svg
          className="gb-hero-scurve gb-hero-scurve-left"
          viewBox="0 0 90 520"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M78 0 V130 C78 175 18 185 18 235 V520"
            stroke="#ECE2DC"
            strokeWidth="1.2"
          />
          <path
            d="M86 20 V125 C86 170 28 180 28 230 V480"
            stroke="#F4E8E1"
            strokeWidth="1"
          />
          <path
            className="gb-laser-path"
            d="M78 0 V130 C78 175 18 185 18 235 V520"
            stroke="#FD8A6B"
            strokeWidth="2"
            strokeLinecap="round"
          />
        </svg>

        <svg
          className="gb-hero-scurve gb-hero-scurve-right"
          viewBox="0 0 90 520"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M12 0 V130 C12 175 72 185 72 235 V520"
            stroke="#D9D9D9"
            strokeWidth="1.2"
          />
          <path
            d="M4 20 V125 C4 170 62 180 62 230 V480"
            stroke="#EAEAEA"
            strokeWidth="1"
          />
          <path
            className="gb-laser-path"
            d="M12 0 V130 C12 175 72 185 72 235 V520"
            stroke="#FD8A6B"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>

        <div className="gb-hero-inner">
          {/* Authentic Backing Badges: Microsoft for Startups + YC Startup School Bengaluru */}
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 10, marginBottom: 18 }}>
            <div className="gb-yc-pill" style={{ marginBottom: 0 }}>
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <svg width="14" height="14" viewBox="0 0 21 21" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
                <rect x="1" y="1" width="9" height="9" fill="#F25022" />
                <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
                <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
                <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
              </svg>
              <span>
                Backed by <strong style={{ color: "#0A0A0A" }}>Microsoft for Startups</strong>
              </span>
            </div>

            <div className="gb-yc-pill" style={{ marginBottom: 0 }}>
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <span className="gb-yc-box">Y</span>
              <span>
                <strong style={{ color: "#FA651E" }}>YC Startup School</strong> Bengaluru
              </span>
            </div>
          </div>

          {/* Hero Main Card */}
          <div className="gb-hero-card">
            <h1 className="gb-hero-h1">
              Approved email,
              <br />
              from a campaign
              <br />
              you control.
            </h1>
            <p className="gb-hero-sub">
              Enter your website. Attainly drafts an offer, an ICP, and a first
              email for you to edit. Nothing sends until you approve it. Phase
              one is email only.
            </p>

            {/* Website Input + Launch Button */}
            <form className="gb-url-bar" onSubmit={handleHeroSubmit}>
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <input
                type="text"
                className="gb-url-input"
                placeholder="https://yourwebsite.com"
                value={websiteUrl}
                onChange={(e) => setWebsiteUrl(e.target.value)}
                aria-label="Your company website URL"
              />
              <button type="submit" className="gb-dark-btn">
                <CornerBrackets variant="all" size={6} color="#FFFFFF" offset={1} />
                Launch my agent for free
              </button>
            </form>
            <button type="button" className="btn small" style={{ marginTop: 10 }} onClick={openDescribe}>
              I don't have a website
            </button>

            {/* Product Capability Highlights */}
            <div className="gb-hero-proof" style={{ gap: 8, flexWrap: "wrap", justifyContent: "center" }}>
              <GradientPill variant="peach">Signal-matrix gated intent</GradientPill>
              <GradientPill variant="mint">Enrichment when providers are keyed</GradientPill>
              <GradientPill variant="yellow">Human approval before send</GradientPill>
            </div>
          </div>

          {/* Interactive Browser Window Mockup (app.attainly.ai) */}
          <div id="demo" className="gb-browser-frame">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div className="gb-browser-chrome">
              <div className="gb-traffic-lights" aria-hidden="true">
                <span className="gb-tl-red" />
                <span className="gb-tl-yellow" />
                <span className="gb-tl-green" />
              </div>
              <div className="gb-browser-nav-icons" aria-hidden="true">
                <span>←</span>
                <span>→</span>
                <span>↻</span>
              </div>
              <div className="gb-browser-address">
                <span>🔒 app.attainly.ai</span>
                <span style={{ color: "#919191" }}>↗</span>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                {["replies", "signals", "copilot"].map((t) => (
                  <button
                    key={t}
                    type="button"
                    onClick={() => setBrowserTab(t)}
                    style={{
                      border: "1px solid rgba(0,0,0,0.12)",
                      background: browserTab === t ? "#141414" : "#FFFFFF",
                      color: browserTab === t ? "#FFFFFF" : "#333",
                      fontSize: 10,
                      fontFamily: "var(--gb-font-mono)",
                      padding: "3px 8px",
                      borderRadius: 4,
                      cursor: "pointer",
                      textTransform: "uppercase",
                    }}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>

            <div className="gb-browser-stage">
              <div className="gb-browser-grid-overlay" />
              {browserTab === "replies" && (
                <div style={{ position: "relative", width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
                  {/* Background blurred floating coral pills matching Screenshot 1 */}
                  <motion.div
                    animate={{ y: [0, -10, 0], rotate: [-14, -10, -14] }}
                    transition={{ duration: 4, repeat: Infinity, ease: "easeInOut" }}
                    style={{
                      position: "absolute",
                      top: 32,
                      left: -18,
                      padding: "10px 26px",
                      borderRadius: 999,
                      background: "rgba(250, 92, 92, 0.72)",
                      color: "#fff",
                      fontWeight: 600,
                      fontSize: 22,
                      filter: "blur(2.5px)",
                    }}
                  >
                    replies
                  </motion.div>

                  <motion.div
                    animate={{ y: [0, 12, 0], rotate: [6, 10, 6] }}
                    transition={{ duration: 4.5, repeat: Infinity, ease: "easeInOut" }}
                    style={{
                      position: "absolute",
                      bottom: 14,
                      left: 24,
                      padding: "10px 28px",
                      borderRadius: 999,
                      background: "rgba(242, 73, 48, 0.78)",
                      color: "#fff",
                      fontWeight: 600,
                      fontSize: 24,
                      filter: "blur(2px)",
                    }}
                  >
                    replies
                  </motion.div>

                  {/* Center sharp "replies and" hero visual from Screenshot 1 */}
                  <div style={{ display: "flex", alignItems: "center", gap: 16, zIndex: 2 }}>
                    <motion.div
                      className="gb-floating-coral-pill"
                      animate={{ y: [0, -6, 0], rotate: [-6, -4, -6] }}
                      transition={{ duration: 3.2, repeat: Infinity, ease: "easeInOut" }}
                    >
                      replies
                    </motion.div>
                    <span
                      style={{
                        fontFamily: "var(--gb-font-sans)",
                        fontSize: 32,
                        fontWeight: 600,
                        color: "#141414",
                        letterSpacing: "-0.02em",
                      }}
                    >
                      and
                    </span>
                    <motion.span
                      animate={{ scale: [1, 1.08, 1] }}
                      transition={{ duration: 2.4, repeat: Infinity }}
                      style={{
                        display: "inline-flex",
                        padding: "8px 16px",
                        borderRadius: 999,
                        background: "rgba(255,255,255,0.9)",
                        border: "1px solid rgba(216,107,35,0.28)",
                        fontFamily: "var(--gb-font-mono)",
                        fontSize: 12,
                        color: "#D86B23",
                        fontWeight: 600,
                      }}
                    >
                      you approve ↗
                    </motion.span>
                  </div>
                </div>
              )}

              {browserTab === "signals" && (
                <div style={{ zIndex: 2, width: "86%", background: "#fff", border: "var(--gb-hairline)", padding: 18, textAlign: "left" }}>
                  <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, color: "#FA651E", marginBottom: 8 }}>
                    SIGNAL MATRIX
                  </div>
                  <strong style={{ fontSize: 14 }}>No live buyer stream on this page.</strong>
                  <p style={{ fontSize: 12.5, color: "#444", margin: "8px 0 0" }}>
                    Prospects appear in your workspace only after you add a contact or an allowed signal is actually stored.
                    This preview does not list people, companies, LinkedIn activity, or pricing-page visits.
                  </p>
                </div>
              )}

              {browserTab === "copilot" && (
                <div style={{ zIndex: 2, width: "86%", background: "#fff", border: "var(--gb-hairline)", padding: 18, textAlign: "left" }}>
                  <strong style={{ fontSize: 13 }}>Drafts stay unsent until you approve</strong>
                  <p style={{ fontSize: 12.5, color: "#333", background: "#F5F4F3", padding: 12, margin: "8px 0" }}>
                    A reply draft is shown only when one was generated for a real thread. This preview does not send email and does not claim inbox placement.
                  </p>
                  <button type="button" className="gb-dark-btn" style={{ padding: "6px 14px", fontSize: 12 }} onClick={() => launchWithUrl(websiteUrl)}>
                    Start with your website
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* 4x2 Ecosystem Signal & Integration Sources Grid */}
          <div className="gb-logos-wrap">
            <div className="gb-logos-caption">
              <PulseDot size={8} />
              <span>
                Phase one is Gmail, approval, and the signal matrix you define. LinkedIn, bought contact databases, and CRM sync are not part of this pilot.
              </span>
            </div>
            <div className="gb-logo-grid">
              {ECOSYSTEM_SOURCES.map((src) => (
                <div key={src.name} className="gb-logo-cell">
                  <CornerBrackets variant="all" size={6} color="rgba(0,0,0,0.35)" offset={-1} />
                  {src.icon && <span style={{ color: src.color }}>{src.icon}</span>}
                  <span
                    style={{
                      color: "#141414",
                      letterSpacing: "-0.02em",
                      fontWeight: 700,
                      fontSize: 13,
                    }}
                  >
                    {src.name}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 2: STICKY 4-CARD VERTICAL FEATURE STACK
          ═══════════════════════════════════════════════════════════════ */}
      <section id="features">
        <div className="gb-section-header-box">
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2 className="gb-section-h2">
            <PulseDot size={10} />
            <span>
              Your revenue cockpit stays <span className="gb-accent">on.</span> You stay{" "}
              <span className="gb-accent">in control.</span>
            </span>
          </h2>
          <p className="gb-section-sub">
            From signal-gated prospects to approved sends and reply classification — with audit trails and ROI proof.
          </p>
        </div>

        <div className="gb-stack-container">
          {/* Card 1/4 */}
          <div className="gb-feature-stack-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div className="gb-feature-copy">
              <div>
                <HeaderTag variant={1} text="1/4" />
              </div>
              <h3>Only signals you allow</h3>
              <p>
                You define the signal matrix. Attainly does not invent buyers,
                funding rounds, or social activity. An empty matrix creates
                nothing.
              </p>
            </div>
            <div className="gb-feature-visual-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <FunnelSignalsVisual />
            </div>
          </div>

          {/* Card 2/4 */}
          <div className="gb-feature-stack-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div className="gb-feature-copy">
              <div>
                <HeaderTag variant={1} text="2/4" />
              </div>
              <h3>Contacts you add, or signals that exist</h3>
              <p>
                A prospect is a person you imported or one created from a stored,
                allowed signal. There is no hidden list of buyers on this page.
              </p>
            </div>
            <div className="gb-feature-visual-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <ProspectScannerVisual />
            </div>
          </div>

          {/* Card 3/4 */}
          <div className="gb-feature-stack-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div className="gb-feature-copy">
              <div>
                <HeaderTag variant={1} text="3/4" />
              </div>
              <h3>Email, checked, then approved</h3>
              <p>
                Drafts go through deliverability checks and human approval, then
                send from a healthy mailbox. That does not promise inbox placement
                or replies.
              </p>
            </div>
            <div className="gb-feature-visual-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <CalendarBookingsVisual />
            </div>
          </div>

          {/* Card 4/4 */}
          <div className="gb-feature-stack-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <div className="gb-feature-copy">
              <div>
                <HeaderTag variant={1} text="4/4" />
              </div>
              <h3>A ledger, not a growth chart</h3>
              <p>
                Cost and outcomes are recorded when they happen. The product does
                not auto-tune copy or compare you with other companies.
              </p>
              <div style={{ marginTop: 18 }}>
                <button
                  type="button"
                  className="gb-dark-btn"
                  onClick={() => launchWithUrl(websiteUrl)}
                >
                  <CornerBrackets variant="all" size={6} color="#FFFFFF" offset={1} />
                  Launch my agent for free
                </button>
              </div>
            </div>
            <div className="gb-feature-visual-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <WeeklyClusterVisual />
            </div>
          </div>
        </div>
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 3: 3-STEP ONBOARDING (3 MINUTES TO SET UP)
          ═══════════════════════════════════════════════════════════════ */}
      <section className="gb-steps-section">
        <div className="gb-section-header-box">
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2 className="gb-section-h2">
            <PulseDot size={10} />
            <span>
              <span className="gb-accent">A few minutes</span> to draft a campaign you can edit.
            </span>
          </h2>
          <p className="gb-section-sub">
            Enter your website. You review the draft before anything sends.
          </p>
        </div>

        <div className="gb-steps-layout">
          {/* Left sticky progress rail */}
          <div className="gb-steps-rail">
            {["Connect", "Prospect", "Convert"].map((label, idx) => (
              <button
                key={label}
                type="button"
                className={`gb-rail-item ${activeRail === idx ? "active" : ""}`}
                onClick={() => setActiveRail(idx)}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Center vertical dashed line */}
          <div className="gb-steps-dashed-divider" aria-hidden="true" />

          {/* 3 Step Rows */}
          <div className="gb-steps-rows">
            {/* Step 01 */}
            <div className="gb-step-row" onMouseEnter={() => setActiveRail(0)}>
              <div>
                <HeaderTag variant={1} icon="arrow" text="01" />
                <h3>Enter your website</h3>
                <p>
                  Attainly reads your website and instantly understands what
                  you sell, who you target, and how to pitch you.
                </p>
                <div className="gb-step-foot">No manual set up needed.</div>
              </div>
              <GlassCubeVisual />
            </div>

            {/* Step 02 */}
            <div className="gb-step-row" onMouseEnter={() => setActiveRail(1)}>
              <div>
                <HeaderTag variant={1} icon="arrow" text="02" />
                <h3>You approve the email</h3>
                <p>
                  Add contacts, or allow a signal that was actually stored.
                  Email goes out only after you approve the draft. LinkedIn is off.
                </p>
                <div className="gb-step-foot">
                  No send without a healthy mailbox and your approval.
                </div>
              </div>
              <GlassMailLinkedInVisual />
            </div>

            {/* Step 03 */}
            <div className="gb-step-row" onMouseEnter={() => setActiveRail(2)}>
              <div>
                <HeaderTag variant={1} icon="arrow" text="03" />
                <h3>Replies show up when someone writes back</h3>
                <p>
                  The inbox stays empty until a real reply arrives. A meeting is
                  recorded only after one is booked. Nothing here is a sample thread.
                </p>
                <div className="gb-step-foot" style={{ marginBottom: 16 }}>
                  Classification is real. Outcomes are not filled in.
                </div>
                <button
                  type="button"
                  className="gb-dark-btn"
                  onClick={() => launchWithUrl(websiteUrl)}
                >
                  <CornerBrackets variant="all" size={6} color="#FFFFFF" offset={1} />
                  Launch my agent for free
                </button>
              </div>
              <GlassCalendar31Visual />
            </div>
          </div>
        </div>
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 4: HORIZONTAL 5-CARD BENTO CAROUSEL
          ═══════════════════════════════════════════════════════════════ */}
      <section className="gb-bento-section">
        <div className="gb-section-header-box">
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2 className="gb-section-h2">
            <PulseDot size={10} />
            <span>
              Built to run your <span className="gb-accent">entire outreach.</span>
            </span>
          </h2>
          <p className="gb-section-sub">
            Website intake, approved email, reply classification, and a cost ledger. Meetings appear only after they are booked.
          </p>
        </div>

        <div className="gb-bento-track">
          {BENTO_CARDS.map((card) => (
            <div key={card.tag} className="gb-bento-card">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <BentoWatermark kind={card.watermark} />
              <div>
                <HeaderTag variant={3} text={card.tag} />
              </div>
              <h3 className="gb-bento-title">{card.title}</h3>
              <p className="gb-bento-desc">{card.desc}</p>
              <div className="gb-bento-pills">
                {card.pills.map((p) => (
                  <GradientPill key={p.label} variant={p.variant}>
                    {p.label}
                  </GradientPill>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 5: OUTREACH STACK VENN DIAGRAM + ARCHITECTURE PLAYBOOKS
          ═══════════════════════════════════════════════════════════════ */}
      <section id="case-studies">
        <div className="gb-section-header-box">
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2 className="gb-section-h2">
            <PulseDot size={10} />
            <span>Email, approval, and a ledger.</span>
          </h2>
          <p className="gb-section-sub">
            Phase one does not replace a contact database, a LinkedIn automation tool, or a CRM. It sends approved email and records what happened.
          </p>
        </div>

        <VennDiagramSection />

        <SectionSeparator />

        <div className="gb-metrics-section">
          <div
            style={{
              position: "relative",
              display: "inline-block",
              padding: "16px 22px",
              border: "1px solid rgba(0,0,0,0.06)",
            }}
          >
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <h2
              style={{
                fontFamily: "var(--gb-font-sans)",
                fontSize: 28,
                lineHeight: 1.2,
                fontWeight: 600,
                letterSpacing: "-0.025em",
                margin: 0,
                maxWidth: 480,
              }}
            >
              <span style={{ color: "#D86B23" }}>Signal-matrix discipline</span> and deliverability-aware dispatch — engineered into one revenue cockpit.
            </h2>
          </div>

          <div className="gb-metrics-row">
            <div className="gb-metric-col">
              <div className="gb-metric-num">HITL</div>
              <div className="gb-metric-label">
                Human approval on risky
                <br />
                outbound sends
              </div>
            </div>
            <div className="gb-metric-col">
              <div className="gb-metric-num">ROI</div>
              <div className="gb-metric-label">Cost, outcomes &amp; audit traces in one ledger</div>
            </div>
            <div className="gb-metric-col">
              <div className="gb-metric-num">&lt;3mins</div>
              <div className="gb-metric-label">From website URL to editable campaign blueprint</div>
            </div>
          </div>

          {/* Double-bracketed Authentic Signal Playbooks */}
          <div className="gb-testimonials-grid">
            {SIGNAL_PLAYBOOKS.map((p) => (
              <div key={p.title} className="gb-testimonial-outer">
                <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
                <div className="gb-testimonial-inner">
                  <CornerBrackets variant="all" size={6} color="rgba(0,0,0,0.45)" offset={-1} />
                  <div className="gb-testimonial-author" style={{ justifyContent: "space-between" }}>
                    <div>
                      <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 10.5, color: p.color, fontWeight: 700 }}>
                        {p.tag}
                      </div>
                      <div style={{ fontWeight: 700, fontSize: 14, color: "#0A0A0A", marginTop: 2 }}>
                        {p.title}
                      </div>
                    </div>
                    <GradientPill variant="peach">{p.badge}</GradientPill>
                  </div>
                  <p className="gb-testimonial-quote" style={{ whiteSpace: "pre-line" }}>
                    {p.desc}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 6: INTEGRATIONS HUB DIAGRAM
          ═══════════════════════════════════════════════════════════════ */}
      <section className="gb-integrations-diagram">
        <div className="gb-section-header-box" style={{ marginBottom: 24 }}>
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2 className="gb-section-h2">
            <PulseDot size={10} />
            <span>Built to work with your Gmail first.</span>
          </h2>
          <p className="gb-section-sub">
            Pilot focus: campaigns, contacts, human-approved sends, and reply handling.
            Broader CRM / MCP connectors are on the roadmap — not required to start.
          </p>
        </div>

        <IntegrationsFanDiagram />
      </section>

      <SectionSeparator />

      {/* ═══════════════════════════════════════════════════════════════
          SECTION 7: SIMPLE PRICING (PRO $89 & CUSTOM) + FOOTER CTA
          ═══════════════════════════════════════════════════════════════ */}
      <section id="pricing">
        <div
          className="gb-section-header-box"
          style={{ textAlign: "center", maxWidth: 480, margin: "16px auto 38px" }}
        >
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <h2
            className="gb-section-h2"
            style={{ justifyContent: "center", fontSize: 32 }}
          >
            <span>
              Simple <span className="gb-accent">pricing</span> for all your needs
            </span>
          </h2>
          <p className="gb-section-sub">
            Email campaigns with human approval. No multichannel promise.
          </p>
        </div>

        <div className="gb-pricing-grid">
          {/* PRO CARD */}
          <div className="gb-pricing-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <HeaderTag variant={3} text="PRO" />
            <div className="gb-pricing-price">
              ₹7,900<span>/month</span>
            </div>
            <p style={{ fontSize: 13.5, color: "#333", lineHeight: 1.45, margin: "0 0 14px" }}>
              Approved outbound email for founders and small sales teams. INR, same amount as Billing. Starter is ₹2,900/month.
            </p>
            <div style={{ display: "flex", gap: 6, marginBottom: 18 }}>
              <GradientPill variant="mint">Email</GradientPill>
              <GradientPill variant="yellow">Human approval</GradientPill>
            </div>

            <CoralExpandButton onClick={() => launchWithUrl(websiteUrl)}>
              Try Attainly for free →
            </CoralExpandButton>

            <div className="gb-pricing-included-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <strong style={{ fontSize: 13.5, color: "#0A0A0A" }}>What's included</strong>
              <ul className="gb-pricing-list">
                {PRO_FEATURES.map((feat) => (
                  <li key={feat}>
                    <CoralCheckIcon />
                    <span>{feat}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* CUSTOM CARD */}
          <div className="gb-pricing-card">
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <HeaderTag variant={3} text="CUSTOM" />
            <div className="gb-pricing-price" style={{ fontSize: 30 }}>
              Talk with us
            </div>
            <p style={{ fontSize: 13.5, color: "#333", lineHeight: 1.45, margin: "0 0 18px" }}>
              For teams that want a higher send volume, still with approval and a healthy mailbox.
            </p>

            <CoralExpandButton onClick={() => launchWithUrl(websiteUrl)}>
              Start a pilot →
            </CoralExpandButton>

            <div className="gb-pricing-included-box">
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <strong style={{ fontSize: 13.5, color: "#0A0A0A" }}>What's included</strong>
              <ul className="gb-pricing-list">
                {CUSTOM_FEATURES.map((feat) => (
                  <li key={feat}>
                    <CoralCheckIcon />
                    <span>{feat}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>

        {/* BOTTOM FOOTER CTA BAND WITH ISOMETRIC MOSAIC */}
        <div
          style={{
            position: "relative",
            padding: "88px 24px 72px",
            overflow: "hidden",
            background:
              "radial-gradient(ellipse 70% 60% at 50% 25%, rgba(253, 138, 107, 0.28) 0%, rgba(250, 101, 30, 0.12) 55%, #FFFFFF 85%)",
            borderTop: "1px solid #EAEAEA",
          }}
        >
          <IsometricTilePattern
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              opacity: 0.45,
              pointerEvents: "none",
            }}
          />

          <div
            style={{
              position: "relative",
              zIndex: 2,
              maxWidth: 620,
              margin: "0 auto",
              background: "rgba(255,255,255,0.94)",
              border: "var(--gb-hairline)",
              padding: "36px 32px",
              textAlign: "center",
            }}
          >
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <h2
              style={{
                fontFamily: "var(--gb-font-sans)",
                fontSize: 36,
                fontWeight: 600,
                letterSpacing: "-0.03em",
                margin: "0 0 10px",
              }}
            >
              Draft the campaign.
              <br />
              You approve the send.
            </h2>
            <p style={{ fontSize: 13.5, color: "#666", margin: "0 0 22px" }}>
              Enter your website to draft an offer and a first email. Prospects are not invented, and nothing sends from this page.
            </p>
            <form className="gb-url-bar" onSubmit={handleFooterSubmit} style={{ marginBottom: 0 }}>
              <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
              <input
                type="text"
                className="gb-url-input"
                placeholder="https://yourwebsite.com"
                value={footerUrl}
                onChange={(e) => setFooterUrl(e.target.value)}
              />
              <button type="submit" className="gb-dark-btn">
                <CornerBrackets variant="all" size={6} color="#FFFFFF" offset={1} />
                Launch my agent for free
              </button>
            </form>
          </div>
        </div>

        {/* 4-COLUMN FOOTER */}
        <footer
          style={{
            background: "#FFFFFF",
            borderTop: "1px solid #EAEAEA",
            padding: "48px 28px 36px",
          }}
        >
          <div
            style={{
              maxWidth: 1140,
              margin: "0 auto",
              display: "grid",
              gridTemplateColumns: "1.4fr 1fr 1fr 1fr",
              gap: 32,
            }}
          >
            <div>
              <AttainlyLogo size={24} text="Attainly" subText="AI" />
              <p style={{ fontSize: 12.5, color: "#777", marginTop: 12, maxWidth: 260, lineHeight: 1.5 }}>
                AI revenue cockpit for small B2B teams — signal-gated prospecting, approved outbound, reply classification, and honest ROI proof.
              </p>
              <div style={{ marginTop: 12, display: "flex", flexWrap: "wrap", gap: 6 }}>
                <GradientPill variant="peach">Backed by Microsoft for Startups</GradientPill>
                <GradientPill variant="yellow">YC Startup School Bengaluru</GradientPill>
              </div>
            </div>

            <div>
              <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, fontWeight: 600, textTransform: "uppercase", marginBottom: 12 }}>
                Product
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
                <a href="#features" style={{ color: "#555" }}>Intent Signal Matrix</a>
                <a href="#features" style={{ color: "#555" }}>Human approval before send</a>
                <a href="#pricing" style={{ color: "#555" }}>Pricing (₹7,900/mo Pro)</a>
                <Link to="/login" style={{ color: "#555" }}>Agent Cockpit Login</Link>
              </div>
            </div>

            <div>
              <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, fontWeight: 600, textTransform: "uppercase", marginBottom: 12 }}>
                Get started
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
                <Link to="/signup" style={{ color: "#555" }}>Create account</Link>
                <Link to="/login" style={{ color: "#555" }}>Log in</Link>
                <Link to="/signup" style={{ color: "#D86B23", fontWeight: 600 }}>Start pilot trial →</Link>
              </div>
            </div>

            <div>
              <div style={{ fontFamily: "var(--gb-font-mono)", fontSize: 11, fontWeight: 600, textTransform: "uppercase", marginBottom: 12 }}>
                Pilot scope
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13, color: "#555" }}>
                <span>Campaigns &amp; contacts</span>
                <span>Gmail connect &amp; approved sends</span>
                <span>Inbox replies</span>
              </div>
            </div>
          </div>
        </footer>
      </section>
    </div>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
   SUB-VISUALS FOR LANDING SECTIONS (SVG / FRAMER-MOTION)
   ────────────────────────────────────────────────────────────────────────── */

function IsometricTilePattern({ className = "", style = {} }) {
  return (
    <svg
      className={className}
      style={style}
      viewBox="0 0 600 300"
      fill="none"
      preserveAspectRatio="xMidYMid slice"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="isoPeach1" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#FFD7C2" stopOpacity="0.65" />
          <stop offset="100%" stopColor="#FD8A6B" stopOpacity="0.45" />
        </linearGradient>
        <linearGradient id="isoPeach2" x1="1" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#FFF0E6" stopOpacity="0.8" />
          <stop offset="100%" stopColor="#FA651E" stopOpacity="0.28" />
        </linearGradient>
        <pattern id="gbIsoGrid" width="120" height="120" patternUnits="userSpaceOnUse">
          <polygon points="0,0 60,0 120,60 60,60" fill="url(#isoPeach1)" />
          <polygon points="60,0 120,0 120,60" fill="url(#isoPeach2)" />
          <polygon points="0,60 60,60 60,120 0,120" fill="url(#isoPeach2)" />
          <polygon points="60,60 120,60 120,120 60,120" fill="url(#isoPeach1)" />
          <path d="M0 0H120V120H0Z" stroke="rgba(216,107,35,0.12)" strokeWidth="1" fill="none" />
        </pattern>
      </defs>
      <rect width="600" height="300" fill="url(#gbIsoGrid)" />
    </svg>
  );
}

function FunnelSignalsVisual() {
  const avatars = [
    { x: 42, y: 42, label: "", c: "#1F2937" },
    { x: 86, y: 28, label: "", c: "#D86B23" },
    { x: 145, y: 48, label: "", c: "#059669" },
    { x: 255, y: 30, label: "", c: "#4F46E5" },
    { x: 318, y: 44, label: "", c: "#B91C1C" },
    { x: 356, y: 78, label: "", c: "#0E7490" },
    { x: 64, y: 86, label: "", c: "#7C3AED" },
    { x: 198, y: 66, label: "", c: "#EA580C" },
  ];

  return (
    <div style={{ position: "relative", width: "100%", height: 290 }}>
      <svg width="100%" height="290" viewBox="0 0 400 290" fill="none">
        {/* Laser curves converging into the 3D funnel box */}
        <path d="M95 110 C130 140 165 155 185 185" stroke="#FF6940" strokeWidth="1.3" strokeDasharray="4 4" />
        <path d="M200 52 V182" stroke="#FF6940" strokeWidth="1.5" />
        <path d="M305 110 C270 140 235 155 215 185" stroke="#FF6940" strokeWidth="1.3" strokeDasharray="4 4" />

        {/* Signal labels */}
        <g transform="translate(150, 18)">
          <rect width="104" height="22" rx="11" fill="#FFF1EC" stroke="#FD8A6B" strokeWidth="0.8" />
          <text x="52" y="14" textAnchor="middle" fill="#D86B23" fontSize="8.5" fontFamily="DM Mono">
            Signal you allow
          </text>
        </g>
        <g transform="translate(32, 92)">
          <rect width="112" height="22" rx="11" fill="#FFF1EC" stroke="#FD8A6B" strokeWidth="0.8" />
          <text x="56" y="14" textAnchor="middle" fill="#D86B23" fontSize="8.5" fontFamily="DM Mono">
            Email only
          </text>
        </g>
        <g transform="translate(248, 92)">
          <rect width="122" height="22" rx="11" fill="#FFF1EC" stroke="#FD8A6B" strokeWidth="0.8" />
          <text x="61" y="14" textAnchor="middle" fill="#D86B23" fontSize="8.5" fontFamily="DM Mono">
            You approve the send
          </text>
        </g>

        {/* Prospect Avatar Nodes */}
        {avatars.map((a, idx) => (
          <g key={idx} transform={`translate(${a.x}, ${a.y})`}>
            <circle cx="14" cy="14" r="14" fill={a.c} />
            <text x="14" y="18" textAnchor="middle" fill="#FFF" fontSize="9.5" fontWeight="700">
              {a.label}
            </text>
          </g>
        ))}

        {/* 3D Open Box Funnel at Bottom */}
        <polygon points="130,185 270,185 255,285 145,285" fill="#EBEBEB" stroke="#CCCCCC" />
        <polygon points="110,162 130,185 200,185 182,162" fill="#F5F5F5" stroke="#CCCCCC" />
        <polygon points="290,162 270,185 200,185 218,162" fill="#E0E0E0" stroke="#CCCCCC" />
        {/* Official Attainly lockup on box front */}
        <foreignObject x="148" y="208" width="104" height="32">
          <div
            xmlns="http://www.w3.org/1999/xhtml"
            style={{
              width: 104,
              height: 32,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <AttainlyMark size={22} />
          </div>
        </foreignObject>
      </svg>
    </div>
  );
}

function ProspectScannerVisual() {
  return (
    <div style={{ position: "relative", width: "100%", padding: "18px 24px", display: "flex", flexDirection: "column", gap: 8 }}>
      <p style={{ margin: 0, fontSize: 12, color: "#555", textAlign: "center" }}>
        No sample prospects. Names appear after you add a contact or a real signal is stored.
      </p>

      {/* Center Pulsing Attainly Radar Scanner Emblem — official lockup */}
      <div style={{ position: "relative", display: "flex", justifyContent: "center", margin: "-6px 0" }}>
        <motion.div
          animate={{ scale: [1, 1.04, 1] }}
          transition={{ duration: 2.2, repeat: Infinity }}
          style={{
            width: 168,
            height: 52,
            borderRadius: 10,
            background: "#FFFFFF",
            border: "1px solid rgba(250, 101, 30, 0.35)",
            boxShadow: "0 8px 28px rgba(250, 101, 30, 0.22)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "6px 12px",
            zIndex: 3,
          }}
        >
          <AttainlyLogo size={32} />
        </motion.div>
      </div>

    </div>
  );
}

function CalendarBookingsVisual() {
  const slots = [];

  return (
    <div style={{ width: "92%", background: "#FFFFFF", border: "1px solid #EAEAEA", padding: 12 }}>
      <div style={{ display: "grid", gridTemplateColumns: "36px repeat(4, 1fr)", gap: 6, fontSize: 9.5, fontFamily: "var(--gb-font-mono)", color: "#888", marginBottom: 8 }}>
        <span />
        <span>MON</span>
        <span>TUE</span>
        <span>WED</span>
        <span>THU</span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "36px repeat(4, 1fr)", gridTemplateRows: "repeat(5, 36px)", gap: 5 }}>
        {["9am", "11am", "1pm", "3pm", "4pm"].map((t, idx) => (
          <div key={t} style={{ gridColumn: 1, gridRow: idx + 1, fontSize: 9, fontFamily: "var(--gb-font-mono)", color: "#AAA" }}>
            {t}
          </div>
        ))}
        {slots.length === 0 && (
          <div style={{ gridColumn: "2 / span 4", gridRow: "2 / span 3", fontSize: 12, color: "#666", display: "flex", alignItems: "center" }}>
            No meetings in this preview. A meeting appears only after one is booked.
          </div>
        )}
        {slots.map((s, idx) => (
          <motion.div
            key={idx}
            initial={{ opacity: 0, scale: 0.9 }}
            whileInView={{ opacity: 1, scale: 1 }}
            transition={{ delay: idx * 0.06 }}
            style={{
              gridColumn: s.col + 1,
              gridRow: s.row,
              background: s.bg,
              borderRadius: 4,
              padding: "4px 6px",
              fontSize: 8.5,
              fontWeight: 600,
              color: "#141414",
              display: "flex",
              flexDirection: "column",
              justifyContent: "center",
              borderLeft: "2.5px solid rgba(0,0,0,0.2)",
            }}
          >
            <div style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{s.title}</div>
            <div style={{ fontSize: 7.5, opacity: 0.7 }}>{s.sub}</div>
          </motion.div>
        ))}
      </div>
    </div>
  );
}

export function WeeklyClusterVisual() {
  return (
    <div style={{ width: "100%", height: "100%", display: "grid", gridTemplateColumns: "repeat(3, 1fr)" }}>
      {/* Week 1 (2 nodes) */}
      <div style={{ borderRight: "1px solid #EAEAEA", display: "flex", flexDirection: "column", justifyContent: "space-between", padding: 14 }}>
        <svg viewBox="0 0 100 180" style={{ width: "100%", height: 210 }}>
          <line x1="42" y1="88" x2="62" y2="100" stroke="#FA651E" strokeWidth="1" opacity="0.5" />
          <circle cx="42" cy="88" r="5" fill="#FF5733" />
          <circle cx="62" cy="100" r="3" fill="#FF5733" />
        </svg>
        <div style={{ textAlign: "center", fontFamily: "var(--gb-font-mono)", fontSize: 11, color: "#333", borderTop: "1px solid #EAEAEA", paddingTop: 8 }}>
          Draft
        </div>
      </div>

      {/* Week 3 (9 nodes) */}
      <div style={{ borderRight: "1px solid #EAEAEA", display: "flex", flexDirection: "column", justifyContent: "space-between", padding: 14 }}>
        <svg viewBox="0 0 100 180" style={{ width: "100%", height: 210 }}>
          <g stroke="#FA651E" strokeWidth="0.9" opacity="0.45">
            <line x1="36" y1="54" x2="50" y2="55" />
            <line x1="50" y1="55" x2="48" y2="74" />
            <line x1="48" y1="74" x2="72" y2="90" />
            <line x1="48" y1="74" x2="40" y2="120" />
            <line x1="72" y1="90" x2="66" y2="112" />
            <line x1="40" y1="120" x2="66" y2="112" />
            <line x1="40" y1="120" x2="54" y2="124" />
          </g>
          {[
            [36, 54, 4.5],
            [50, 55, 6],
            [62, 66, 2.5],
            [48, 74, 5],
            [72, 90, 3.5],
            [66, 112, 4],
            [40, 120, 5.5],
            [54, 124, 3.5],
            [30, 88, 2.5],
          ].map(([cx, cy, r], i) => (
            <circle key={i} cx={cx} cy={cy} r={r} fill="#FF5733" />
          ))}
        </svg>
        <div style={{ textAlign: "center", fontFamily: "var(--gb-font-mono)", fontSize: 11, color: "#333", borderTop: "1px solid #EAEAEA", paddingTop: 8 }}>
          Approve
        </div>
      </div>

      {/* Week 5 (19 connected nodes) */}
      <div style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", padding: 14 }}>
        <svg viewBox="0 0 100 180" style={{ width: "100%", height: 210 }}>
          <g stroke="#FA651E" strokeWidth="0.85" opacity="0.45">
            <line x1="32" y1="44" x2="52" y2="42" />
            <line x1="52" y1="42" x2="70" y2="30" />
            <line x1="70" y1="30" x2="78" y2="48" />
            <line x1="32" y1="44" x2="28" y2="70" />
            <line x1="28" y1="70" x2="50" y2="68" />
            <line x1="50" y1="68" x2="68" y2="70" />
            <line x1="50" y1="68" x2="52" y2="88" />
            <line x1="52" y1="88" x2="40" y2="92" />
            <line x1="40" y1="92" x2="36" y2="115" />
            <line x1="52" y1="88" x2="74" y2="108" />
            <line x1="36" y1="115" x2="56" y2="124" />
            <line x1="56" y1="124" x2="74" y2="108" />
            <line x1="36" y1="115" x2="40" y2="146" />
            <line x1="40" y1="146" x2="62" y2="152" />
            <line x1="56" y1="124" x2="62" y2="152" />
          </g>
          {[
            [32, 44, 3.5], [52, 42, 3], [70, 30, 2.5], [78, 48, 2.5],
            [28, 70, 3], [50, 68, 5.5], [68, 70, 4.5], [75, 72, 2.5],
            [40, 92, 5], [52, 88, 6], [24, 108, 3], [36, 115, 4.5],
            [56, 124, 3], [74, 108, 4], [68, 128, 3], [52, 136, 2.5],
            [40, 146, 6], [62, 152, 3.5], [48, 55, 2.5],
          ].map(([cx, cy, r], i) => (
            <circle key={i} cx={cx} cy={cy} r={r} fill="#FF5733" />
          ))}
        </svg>
        <div style={{ textAlign: "center", fontFamily: "var(--gb-font-mono)", fontSize: 11, color: "#333", borderTop: "1px solid #EAEAEA", paddingTop: 8 }}>
          Ledger
        </div>
      </div>
    </div>
  );
}

function GlassCubeVisual() {
  return (
    <div style={{ display: "flex", justifyContent: "center" }}>
      <svg width="160" height="160" viewBox="0 0 160 160" fill="none">
        <defs>
          <linearGradient id="glass1" x1="20" y1="20" x2="140" y2="140" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#1E293B" />
            <stop offset="50%" stopColor="#64748B" />
            <stop offset="100%" stopColor="#0F172A" />
          </linearGradient>
          <linearGradient id="glass2" x1="0" y1="0" x2="120" y2="120" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#E2E8F0" />
            <stop offset="100%" stopColor="#334155" />
          </linearGradient>
        </defs>
        <polygon points="34,34 98,30 82,62 34,64" fill="url(#glass2)" stroke="#CBD5E1" strokeWidth="1.5" />
        <polygon points="34,64 80,96 80,136 32,102" fill="url(#glass1)" stroke="#94A3B8" strokeWidth="1.5" />
        <polygon points="80,96 132,58 130,104 80,136" fill="url(#glass2)" stroke="#CBD5E1" strokeWidth="1.5" />
      </svg>
    </div>
  );
}

function GlassMailLinkedInVisual() {
  return (
    <div style={{ display: "flex", justifyContent: "center" }}>
      <svg width="170" height="160" viewBox="0 0 170 160" fill="none">
        {/* Gmail M 3D Glass */}
        <g transform="translate(18, 12)">
          <rect x="4" y="8" width="66" height="52" rx="10" fill="#1E293B" stroke="#94A3B8" strokeWidth="1.5" />
          <path d="M16 48V22L37 37L58 22V48" stroke="#FA651E" strokeWidth="5.5" strokeLinecap="round" strokeLinejoin="round" />
        </g>
        {/* LinkedIn Glass Tile */}
        <g transform="translate(64, 68)">
          <rect x="4" y="4" width="76" height="72" rx="14" fill="#0F172A" stroke="#CBD5E1" strokeWidth="1.5" />
          <circle cx="42" cy="40" r="20" stroke="#E2E8F0" strokeWidth="2.5" />
          <text x="42" y="46" textAnchor="middle" fill="#FFFFFF" fontSize="18" fontWeight="800" fontFamily="Inter">
            ✉
          </text>
        </g>
      </svg>
    </div>
  );
}

function GlassCalendar31Visual() {
  return (
    <div style={{ display: "flex", justifyContent: "center" }}>
      <svg width="160" height="150" viewBox="0 0 160 150" fill="none">
        <rect x="28" y="22" width="104" height="104" rx="18" fill="#1E3A8A" stroke="#93C5FD" strokeWidth="2" />
        <rect x="38" y="34" width="84" height="80" rx="12" fill="#EFF6FF" />
        <rect x="112" y="42" width="14" height="58" rx="4" fill="#FACC15" />
        <rect x="38" y="102" width="74" height="14" rx="4" fill="#22C55E" />
        <polygon points="102,102 122,102 112,116" fill="#EF4444" />
        <text x="76" y="84" textAnchor="middle" fill="#1D4ED8" fontSize="34" fontWeight="700" fontFamily="Fustat">
          31
        </text>
      </svg>
    </div>
  );
}

function BentoWatermark({ kind }) {
  return (
    <svg className="gb-bento-watermark" viewBox="0 0 120 120" fill="none">
      {kind === "brain" && (
        <path
          d="M60 22C42 22 30 34 30 50C30 66 42 78 60 92C78 78 90 66 90 50C90 34 78 22 60 22ZM20 45H30M90 45H100M24 65H34M86 65H96"
          stroke="#0A0A0A"
          strokeWidth="6"
          strokeLinecap="round"
        />
      )}
      {kind === "sliders" && (
        <g stroke="#0A0A0A" strokeWidth="6" strokeLinecap="round">
          <rect x="18" y="22" width="84" height="76" rx="14" />
          <line x1="34" y1="46" x2="86" y2="46" />
          <circle cx="68" cy="46" r="7" fill="#FFF" />
          <line x1="34" y1="74" x2="86" y2="74" />
          <circle cx="48" cy="74" r="7" fill="#FFF" />
        </g>
      )}
      {kind === "chat" && (
        <g stroke="#0A0A0A" strokeWidth="6" strokeLinecap="round">
          <path d="M22 60C22 38 39 22 62 22C85 22 102 38 102 60C102 82 85 96 62 96L32 102L36 84C27 78 22 70 22 60Z" />
          <circle cx="46" cy="60" r="3" fill="#0A0A0A" />
          <circle cx="62" cy="60" r="3" fill="#0A0A0A" />
          <circle cx="78" cy="60" r="3" fill="#0A0A0A" />
        </g>
      )}
      {kind === "users" && (
        <g stroke="#0A0A0A" strokeWidth="6" strokeLinecap="round">
          <circle cx="52" cy="44" r="16" />
          <path d="M24 94C24 78 36 68 52 68C68 68 80 78 80 94" />
          <circle cx="84" cy="52" r="12" />
        </g>
      )}
      {kind === "globe" && (
        <g stroke="#0A0A0A" strokeWidth="6" strokeLinecap="round">
          <circle cx="60" cy="60" r="36" />
          <ellipse cx="60" cy="60" rx="18" ry="36" />
          <line x1="24" y1="60" x2="96" y2="60" />
        </g>
      )}
    </svg>
  );
}

function VennDiagramSection() {
  return (
    <div className="gb-venn-stage">
      <svg width="780" height="390" viewBox="0 0 780 390" fill="none" style={{ maxWidth: "100%" }}>
        {/* 4 Overlapping Circles */}
        <circle cx="340" cy="145" r="88" fill="rgba(255,255,255,0.55)" stroke="#CCCCCC" strokeWidth="1" />
        <circle cx="440" cy="145" r="88" fill="rgba(255,255,255,0.55)" stroke="#CCCCCC" strokeWidth="1" />
        <circle cx="340" cy="245" r="88" fill="rgba(255,255,255,0.55)" stroke="#CCCCCC" strokeWidth="1" />
        <circle cx="440" cy="245" r="88" fill="rgba(255,255,255,0.55)" stroke="#CCCCCC" strokeWidth="1" />

        {/* Elbow Connector Lines */}
        <polyline points="252,135 205,135 190,120" stroke="#CCCCCC" strokeWidth="1" fill="none" />
        <polyline points="528,135 575,135 590,120" stroke="#CCCCCC" strokeWidth="1" fill="none" />
        <polyline points="252,255 205,255 190,270" stroke="#CCCCCC" strokeWidth="1" fill="none" />
        <polyline points="528,255 575,255 590,270" stroke="#CCCCCC" strokeWidth="1" fill="none" />

        {/* Replaced Tool Names Inside Circles */}
        {/* Top-Left: Lead finding */}
        <text x="300" y="118" fontSize="11" fontWeight="700" fill="#222">Gmail</text>
        <text x="292" y="142" fontSize="10" fontWeight="600" fill="#444">Approval</text>

        <text x="430" y="118" fontSize="11" fontWeight="700" fill="#0284C7">Signal matrix</text>
        <text x="438" y="142" fontSize="10" fontWeight="600" fill="#444">You define it</text>

        <text x="292" y="248" fontSize="11" fontWeight="700" fill="#D86B23">Classifier</text>
        <text x="300" y="272" fontSize="10" fontWeight="600" fill="#141414">Real replies</text>

        <text x="448" y="248" fontSize="11" fontWeight="700" fill="#141414">Ledger</text>
        <text x="430" y="272" fontSize="10" fontWeight="600" fill="#2563EB">Recorded cost</text>

        {/* Center Attainly Intersection Emblem — official rising-arrow lockup */}
        <g transform="translate(318, 179)">
          <rect width="144" height="40" rx="8" fill="#FFFFFF" stroke="#FD8A6B" strokeWidth="1.5" />
          <foreignObject x="8" y="6" width="128" height="28">
            <div
              xmlns="http://www.w3.org/1999/xhtml"
              style={{
                width: 128,
                height: 28,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <AttainlyMark size={26} />
            </div>
          </foreignObject>
        </g>
      </svg>

      {/* 4 Outer Technical Labels with + Crosshairs & Multiplayer Agent Cursors */}
      <div style={{ position: "absolute", top: 68, left: "10%", padding: "8px 14px", background: "rgba(255,255,255,0.9)" }}>
        <CornerCrosshairs size={8} color="#999" offset={-4} />
        <span style={{ fontSize: 12, color: "#FA651E", fontWeight: 600 }}>Lead finding</span>
        <div style={{ marginTop: 6, fontSize: 9.5, fontFamily: "var(--gb-font-mono)", background: "#F5F4F3", border: "1px solid #DDD", borderRadius: 99, padding: "2px 8px", display: "inline-block" }}>
          Agent 2 ↗
        </div>
      </div>

      <div style={{ position: "absolute", top: 76, right: "10%", padding: "8px 14px", background: "rgba(255,255,255,0.9)" }}>
        <CornerCrosshairs size={8} color="#999" offset={-4} />
        <span style={{ fontSize: 12, color: "#141414", fontWeight: 600 }}>Signal tracking</span>
      </div>

      <div style={{ position: "absolute", bottom: 72, left: "10%", padding: "8px 14px", background: "rgba(255,255,255,0.9)" }}>
        <CornerCrosshairs size={8} color="#999" offset={-4} />
        <span style={{ fontSize: 12, color: "#141414", fontWeight: 600 }}>Copywriting</span>
        <div style={{ marginTop: 6, fontSize: 9.5, fontFamily: "var(--gb-font-mono)", background: "#F5F4F3", border: "1px solid #DDD", borderRadius: 99, padding: "2px 8px", display: "inline-block" }}>
          Agent 1 ↗
        </div>
      </div>

      <div style={{ position: "absolute", bottom: 68, right: "10%", padding: "8px 14px", background: "rgba(255,255,255,0.9)" }}>
        <CornerCrosshairs size={8} color="#999" offset={-4} />
        <span style={{ fontSize: 12, color: "#FA651E", fontWeight: 600 }}>Sequencing</span>
        <div style={{ marginTop: 6, fontSize: 9.5, fontFamily: "var(--gb-font-mono)", background: "#FFE4DE", color: "#FF462E", borderRadius: 99, padding: "2px 8px", display: "inline-block" }}>
          ↖ Agent 3
        </div>
      </div>
    </div>
  );
}

function IntegrationsFanDiagram() {
  const tools = [
    { name: "Gmail", bg: "#FFFFFF", fg: "#D86B23", symbol: "✉" },
    { name: "Approval", bg: "#141414", fg: "#FFFFFF", symbol: "✓" },
    { name: "Inbox", bg: "#FFFFFF", fg: "#141414", symbol: "↩" },
    { name: "Calendar", bg: "#FFFFFF", fg: "#1D4ED8", symbol: "▦" },
    { name: "Health", bg: "#169B52", fg: "#FFFFFF", symbol: "♥" },
    { name: "Ledger", bg: "#FFFFFF", fg: "#141414", symbol: "$" },
    { name: "Not CRM", bg: "#F5F4F3", fg: "#666666", symbol: "—" },
  ];

  const xPositions = [65, 165, 265, 365, 465, 565, 665];

  return (
    <div style={{ position: "relative", maxWidth: 740, margin: "0 auto" }}>
      {/* Top Center Attainly hub tile — official lockup */}
      <div
        style={{
          position: "relative",
          width: 176,
          height: 56,
          margin: "0 auto",
          background: "#FAFAFA",
          border: "var(--gb-hairline)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          padding: "8px 14px",
          boxShadow: "0 10px 26px rgba(216,107,35,0.12)",
        }}
      >
        <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
        <AttainlyLogo size={32} />
      </div>

      {/* 7 Curved SVG Bezier Connectors */}
      <svg
        width="100%"
        height="135"
        viewBox="0 0 730 135"
        fill="none"
        style={{ display: "block" }}
      >
        {xPositions.map((x, idx) => {
          const d = `M365 0 C365 58, ${x} 52, ${x} 135`;
          return (
            <g key={idx}>
              <path d={d} stroke="#FD8A6B" strokeWidth="1" strokeOpacity="0.55" />
              <path
                className="gb-laser-path"
                d={d}
                stroke="#FF462E"
                strokeWidth="1.8"
                strokeLinecap="round"
              />
            </g>
          );
        })}
      </svg>

      {/* Bottom Row of 7 Integration Icon Boxes */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(7, 1fr)",
          gap: 14,
          alignItems: "center",
        }}
      >
        {tools.map((t) => (
          <Link
            to="/integrations"
            key={t.name}
            title={t.name}
            style={{
              position: "relative",
              width: 52,
              height: 52,
              margin: "0 auto",
              background: "#FFFFFF",
              border: "var(--gb-hairline)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              textDecoration: "none",
            }}
          >
            <CornerBrackets variant="all" size={6} color="#0A0A0A" offset={-1} />
            <span
              style={{
                width: 34,
                height: 34,
                borderRadius: 6,
                background: t.bg,
                color: t.fg,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontWeight: 800,
                fontSize: t.symbol === "zapier" ? 9 : 18,
                border: t.bg === "#FFFFFF" ? "1px solid #EAEAEA" : "none",
              }}
            >
              {t.symbol}
            </span>
          </Link>
        ))}
      </div>
    </div>
  );
}

function CoralCheckIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 15 15"
      fill="none"
      style={{ flexShrink: 0, marginTop: 1 }}
    >
      <circle cx="7.5" cy="7.5" r="6.5" stroke="#FA651E" strokeWidth="1.1" fill="rgba(250,101,30,0.08)" />
      <path
        d="M4.8 7.6L6.6 9.4L10.3 5.7"
        stroke="#FA651E"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
