import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext.jsx";
import { AttainlyLogo } from "../components/gojiberry/index.js";

function DraftPreview() {
  const [name, setName] = useState("Sam");
  const [company, setCompany] = useState("Northstar");
  const first = name.trim().split(/\s+/)[0] || "there";
  const team = company.trim() || "your team";
  return (
    <section className="preview-stage" aria-label="Interactive example">
      <div className="draft-example">
        <div className="example-head">
          <h2>Try a sample draft</h2>
          <span className="eyebrow">Preview only</span>
        </div>
        <div className="example-fields">
          <label>First name
            <input autoComplete="off" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>Company
            <input autoComplete="off" value={company} maxLength={64} onChange={(e) => setCompany(e.target.value)} />
          </label>
        </div>
        <div className="example-copy" aria-live="polite">
          <h3>Workshop notes for <mark>{team}</mark></h3>
          <p>Hi <mark>{first}</mark>,</p>
          <p>Thanks for joining the workshop. Would it help if I sent over the planning template we used?</p>
          <p>Alex</p>
        </div>
        <p className="example-footer">Edit either field to preview the message. Nothing is sent.</p>
      </div>
    </section>
  );
}

export default function Landing() {
  const { user } = useAuth();
  const [site, setSite] = useState("");
  const navigate = useNavigate();
  const start = user ? "/explore" : "/signup";
  const action = user ? "New campaign" : "Start free trial";

  function begin(event) {
    event.preventDefault();
    const value = site.trim();
    const field = user ? "website" : "onboarding_website";
    navigate(value ? `${start}?${field}=${encodeURIComponent(value)}` : start);
  }

  return (
    <div className="public-site">
      <a href="#content" className="skip-link">Skip to main content</a>
      <header className="public-head">
        <Link to="/landing" aria-label="Attainly home"><AttainlyLogo size={47} /></Link>
        <nav aria-label="Main">
          <a className="jump" href="#workflow">How it works</a>
          <Link className="jump" to="/companies">Find companies</Link>
          <Link to={user ? "/" : "/login"}>{user ? "Overview" : "Sign in"}</Link>
          <Link className="btn primary" to={start}>{action}</Link>
        </nav>
      </header>
      <main id="content">
        <div className="public-hero">
          <section className="hero-copy">
            <p className="eyebrow">Company research and Gmail outreach</p>
            <h1>Write it once.<br /><span>Review every send.</span></h1>
            <p>Find companies by industry, EU project or hiring activity. Match them with your contacts and track which segments lead to meetings.</p>
            <div className="search-entry">
              <Link className="btn" to="/companies">Find companies <span aria-hidden="true">→</span></Link>
              <span className="muted small">No sign-in needed</span>
            </div>
            <form onSubmit={begin}>
              <label htmlFor="start-site">Company website <span className="muted">(optional)</span></label>
              <div className="site-input">
                <input value={site} onChange={(e) => setSite(e.target.value)} id="start-site"
                  placeholder="yourcompany.com" inputMode="url" autoComplete="url" />
                <button className="btn primary">{user ? "Start a campaign" : "Create workspace"}</button>
              </div>
            </form>
            <p className="muted small">{user
              ? "Choose whether to read your website in the next step."
              : "7-day Pro trial. No card required. Connect Gmail before launch."}</p>
            <p className="small handoff-link">Moving a client? <a href="/app/agency.html">Check opt-outs across exports</a> without signing in.</p>
          </section>
          <DraftPreview />
        </div>
        <section className="public-workflow" id="workflow">
          <p className="eyebrow">How it works</p>
          <h2>From company search to follow‑up</h2>
          <ol>
            <li>
              <h3>Choose an audience</h3>
              <p>Describe your buyers, find similar companies and see their shared topics. Sign in to watch recent remote job listings by role.</p>
            </li>
            <li>
              <h3>Prepare your message</h3>
              <p>Match contacts who asked to hear from you. Review opening lines against their sources and add up to two optional follow-ups.</p>
            </li>
            <li>
              <h3>Review and send</h3>
              <p>Connect Gmail, check your sending domain and approve each email. Turn on reply checks and compare meetings by segment.</p>
            </li>
          </ol>
        </section>
        <section className="public-questions" id="questions">
          <div>
            <p className="eyebrow">Questions</p>
            <h2>Before you start</h2>
          </div>
          <div>
            <details>
              <summary>Where do the company matches come from?</summary>
              <p>Search dated selections from Wikidata and the EU’s CORDIS database, recent remote roles from Himalayas or a CSV from your device. Check each source before using it. A listing alone tells you nothing about permission to email.</p>
              <p>Company search works without buying contact data. You supply any people you choose to contact.</p>
            </details>
            <details>
              <summary>What do I need to send email?</summary>
              <p>A Gmail account with permission to send mail and read replies, an eligible contact and a sending domain that passes launch checks. Google access can depend on your organization’s settings. Passing domain checks cannot guarantee inbox placement.</p>
            </details>
            <details>
              <summary>Can I book meetings without a scheduling service?</summary>
              <p>When a contact expresses interest, record the agreed time directly from their reply. To request an invitation, connect Google Calendar and select a free time.</p>
            </details>
            <details>
              <summary>What can I take with me?</summary>
              <p>Export campaign records as JSON, including contacts, suppressions, job and event history, reply metadata and meetings. The export excludes email copy and inbox contents.</p>
              <p><a href="/app/handoff.html">Check a handoff</a> without signing in. Save the checker to compare campaign history and opt-outs offline after your trial ends.</p>
            </details>
            <details>
              <summary>How do automatic checks work?</summary>
              <p>Workspace owners can enable checks for known threads in active campaigns. New replies go to the inbox for review.
                Google connections in Testing can require reconnecting every seven days. Check the worker status under Mailboxes.</p>
              <p>Consenting testers can report the folder where a test landed. Each placement panel keeps unreported results visible.</p>
            </details>
            <details>
              <summary>What happens after the trial?</summary>
              <p>New accounts get seven days on Pro, then switch to the free plan unless you buy a plan. See current limits and checkout availability under Plan &amp; usage. Your Gmail subscription is separate.</p>
            </details>
          </div>
        </section>
        <section className="ev-invite">
          <div><p className="eyebrow">For agencies</p><h2>Moving a client between sending tools?</h2>
            <p>Try the free opt-out checker or register interest in a guided handoff for one client.
              Proposed pilot price · US$750 once. No payment or files required to express interest.</p></div>
          <Link className="btn" to={user ? "/evidence?view=pilot" : "/signup?pilot=agency"}>Review agency pilot</Link>
        </section>
      </main>
      <footer className="public-foot">
        <AttainlyLogo size={39} />
        <Link to="/privacy">Privacy and data use</Link>
        <Link className="btn primary" to={start}>{action}</Link>
      </footer>
    </div>
  );
}
