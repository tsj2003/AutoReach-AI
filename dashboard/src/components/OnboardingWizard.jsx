import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client.js";
import { useAuth } from "../contexts/AuthContext.jsx";

const emptyCopy = { subject_template: "", body_template: "" };
const mergeField = /\{(?:first_name|full_name|to_name|company|title|offer|icp_fact)\}/g;

function loadSequence(campaign) {
  const main = { ...emptyCopy, wait_days: 0 };
  if (!campaign) return [main];
  main.subject_template = campaign.subject_template || "";
  main.body_template = campaign.body_template || "";
  const emailSteps = (campaign.sequence || []).filter((s) => s.channel === "email");
  if (!emailSteps.length) return [main];
  return emailSteps.map((step, i) => ({
    subject_template: step.subject_template ?? main.subject_template,
    body_template: step.body_template ?? main.body_template,
    wait_days: i === 0 ? 0 : step.wait_days || 3,
  }));
}

function starterText(offer, sender) {
  const signoff = sender?.trim() ? `\n\n${sender.trim()}` : "";
  return `Hi {first_name},\n\n${offer.trim()}\n\nWould a short overview be useful?${signoff}\n\nIf you’d prefer no more emails, please let me know.`;
}

function asSite(value) {
  const input = value.trim();
  if (!input) return "";
  try {
    const url = new URL(input.includes("://") ? input : `https://${input}`);
    if (["http:", "https:"].includes(url.protocol) && url.hostname.includes(".")) {
      return url.origin + url.pathname;
    }
  } catch { /* The inline error explains the expected format. */ }
  return null;
}

function EmailStep({ step, index, update, remove }) {
  const first = index === 0;
  return (
    <fieldset className="email-step">
      <legend>{first ? "First email" : `Follow-up ${index}`}</legend>
      {!first && (
        <div className="section-head">
          <label>Days after the previous email
            <input type="number" min="1" step="1" required value={step.wait_days}
              onChange={(e) => update({ wait_days: e.target.value })} />
          </label>
          <button className="btn" type="button" onClick={remove}>Remove follow-up</button>
        </div>
      )}
      <label>Subject
        <input required value={step.subject_template} pattern=".*\S.*"
          onChange={(e) => update({ subject_template: e.target.value })} />
      </label>
      <label>Email body
        <textarea required rows={first ? 10 : 4} value={step.body_template}
          onChange={(e) => update({ body_template: e.target.value })} />
      </label>
    </fieldset>
  );
}

export default function OnboardingWizard({ campaign, website }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState(campaign?.customer_name || "");
  const [offer, setOffer] = useState(campaign?.offer || "");
  const [audience, setAudience] = useState(campaign?.icp_description || "");
  const [budget, setBudget] = useState(campaign?.monthly_budget_cents ? (campaign.monthly_budget_cents / 100).toFixed(2) : "");
  const [outcome, setOutcome] = useState(campaign?.price_per_outcome_cents ? (campaign.price_per_outcome_cents / 100).toFixed(2) : "");
  const [site, setSite] = useState(campaign?.source_website || website);
  const [siteResult, setSiteResult] = useState(null);
  const [siteNotice, setSiteNotice] = useState("");
  const [steps, setSteps] = useState(() => loadSequence(campaign));
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const errorRef = useRef(null);

  function reportError(message) {
    setError(message);
    requestAnimationFrame(() => errorRef.current?.focus());
  }

  function changeStep(index, changes) {
    setSteps((current) => current.map((step, i) => i === index ? { ...step, ...changes } : step));
  }

  async function readSite() {
    const url = asSite(site);
    if (!url) return reportError("Enter a public company website or fill out the campaign yourself.");
    setError("");
    setSiteNotice("");
    setBusy("site");
    try {
      const result = await api.post("/api/onboarding/analyze-website", { url });
      if (result.status === "low_evidence" || result.source === "fallback") {
        setSiteResult(null);
        setSiteNotice("There wasn’t enough information on this website. Describe the offer and audience below.");
        return;
      }
      setSiteResult(result);
      const nextOffer = offer.trim() || result.offer || result.value_proposition || "";
      const nextName = name.trim() || result.company_name || "";
      setName(nextName);
      setOffer(nextOffer);
      setAudience((current) => current.trim() || result.icp_description || result.target_job_titles?.join(", ") || "");
      // Evidence-only intake can carry an unrelated sales template. Compose from
      // the supplied offer unless a model actually generated the message.
      const model = result.source === "llm";
      changeStep(0, {
        subject_template: steps[0].subject_template || (model && result.subject_template) || nextName,
        body_template: steps[0].body_template || (model && result.body_template)
          || (nextOffer ? starterText(nextOffer, user.full_name) : ""),
      });
      setSiteNotice("Filled blank fields from the site. Review the offer, audience and email before saving.");
    } catch (e) {
      reportError(`Website analysis failed. ${e.message} You can still fill in the fields manually.`);
    } finally {
      setBusy("");
    }
  }

  function useOffer() {
    if (steps[0].body_template && !window.confirm("Replace the first email body with a starting message from your offer?")) return;
    changeStep(0, {
      subject_template: steps[0].subject_template || name.trim(),
      body_template: starterText(offer, user.full_name),
    });
  }

  async function save(event) {
    event.preventDefault();
    if (busy) return;
    setError("");
    const cents = Math.round(Number(budget) * 100);
    if (!name.trim() || !offer.trim() || !audience.trim()) return reportError("Enter a campaign name, audience and offer.");
    if (!Number.isSafeInteger(cents) || cents <= 0) return reportError("Set a positive monthly budget in US dollars.");
    const value = Math.round(Number(outcome) * 100);
    if (!Number.isSafeInteger(value) || value < 0) return reportError("Enter a non-negative value for each qualified meeting.");
    for (const step of steps) {
      if (!step.subject_template.trim() || !step.body_template.trim()) return reportError("Every email needs a subject and a message.");
      if (/[{}]/.test(`${step.subject_template}\n${step.body_template}`.replace(mergeField, ""))) {
        return reportError("Check the fields inside braces. Use {first_name}, {full_name}, {company}, {title} or {offer}.");
      }
    }
    const url = asSite(site);
    if (url === null) return reportError("Enter a valid company website or clear the optional field.");
    const sequence = steps.map((step, i) => ({
      kind: "EMAIL", channel: "email", label: i === 0 ? "First email" : `Follow-up ${i}`,
      wait_days: Number(step.wait_days),
      subject_template: step.subject_template.trim(),
      body_template: step.body_template.trim(),
    }));
    const settings = {
      customer_name: name.trim(), offer: offer.trim(), icp_description: audience.trim(),
      price_per_outcome_cents: outcome || campaign?.price_per_outcome_cents ? value : undefined,
      monthly_budget_cents: cents, source_website: url || (campaign ? "" : undefined),
      ...(siteResult ? {
        target_job_titles: siteResult.target_job_titles || [],
        target_locations: siteResult.target_locations || [],
        target_industries: siteResult.target_industries || [],
        search_keywords: siteResult.search_keywords || [],
      } : {}),
      reply_mode: "hitl", agent_type: "copilot", message_mode: "template",
      subject_template: sequence[0].subject_template, body_template: sequence[0].body_template, sequence,
    };
    setBusy("saving");
    try {
      if (campaign) {
        await api.patch(`/api/campaigns/${campaign.id}`, settings);
        navigate(`/campaigns/${campaign.id}`, { replace: true });
      } else {
        const created = await api.post("/api/campaigns", {
          ...settings, start_paused: true, personalize_enabled: false, auto_discover_people: false,
        });
        if (!created.id) throw new Error("The server did not return a campaign ID. Check Campaigns before retrying.");
        navigate(`/campaigns/${created.id}/contacts?setup=1`, { replace: true });
      }
    } catch (e) {
      reportError(e.message);
    } finally {
      setBusy("");
    }
  }

  return (
    <form className="setup-form" onSubmit={save} aria-busy={Boolean(busy)}>
      {error && <div role="alert" ref={errorRef} className="error" tabIndex={-1}>{error}</div>}
      <fieldset disabled={Boolean(busy)} className="setup-grid">
        <section className="card input-panel">
          <h2>Campaign details</h2>
          <label htmlFor="site">Company website <span className="muted">(optional)</span></label>
            <span className="site-input">
              <input id="site" value={site} inputMode="url" placeholder="yourcompany.com"
                onChange={(e) => { setSite(e.target.value); setSiteNotice(""); setSiteResult(null); }} />
              <button type="button" className="btn" onClick={readSite} disabled={!site.trim()}>
                {busy === "site" ? "Reading…" : "Read site"}
              </button>
            </span>
          {siteNotice && <p className="notice" role="status">{siteNotice}</p>}
          <label>Campaign name
            <input required value={name} onChange={(e) => setName(e.target.value)} placeholder="Spring product preview" />
          </label>
          <label>Who is this for?
            <input required value={audience} onChange={(e) => setAudience(e.target.value)} placeholder="Customers who requested a preview" />
          </label>
          <label>What do you offer?
            <textarea required rows="3" value={offer} onChange={(e) => setOffer(e.target.value)}
              placeholder="Describe the problem you solve in one sentence." />
          </label>
          <label>Monthly budget (USD)
            <input type="number" min="0.01" step="0.01" inputMode="decimal" required
              aria-describedby="budget-note" value={budget} onChange={(e) => setBudget(e.target.value)} />
          </label>
          <p className="muted small" id="budget-note">For tracking campaign costs. Your mailbox subscription is separate.</p>
          <details>
            <summary>Track meeting value (optional)</summary>
            <label>Value per qualified meeting (USD)
              <input type="number" min="0" step="0.01" inputMode="decimal" value={outcome}
                onChange={(e) => setOutcome(e.target.value)} />
            </label>
            <p className="muted small">Used to estimate the value of all qualified meetings, including earlier ones. No payment is collected.</p>
          </details>
        </section>
        <section className="card input-panel">
          <div className="section-head">
            <h2>Message</h2>
            <button type="button" className="btn small" disabled={!offer.trim()} onClick={useOffer}>
              Draft from offer
            </button>
          </div>
          <p className="muted small">Use <code>{"{first_name}"}</code> or <code>{"{company}"}</code> for contact details.
            A missing first name becomes “there”.</p>
          {steps.map((step, i) => (
            <EmailStep key={i} index={i} step={step} update={(changes) => changeStep(i, changes)}
              remove={() => setSteps((current) => current.filter((_, n) => n !== i))} />
          ))}
          <button type="button" className="btn small" onClick={() => setSteps((current) => [...current, { ...emptyCopy, wait_days: 3 }])}>
            Add a follow-up
          </button>
        </section>
      </fieldset>
      <div className="setup-footer">
        <span className="muted">{campaign
          ? "Review the saved changes before approving new messages."
          : "The campaign stays paused until you activate it."}</span>
        <button className="btn primary" disabled={Boolean(busy)}>
          {busy === "saving" ? "Saving…" : campaign ? "Save changes" : "Save & add contacts"}
        </button>
      </div>
      {campaign && <Link to={`/campaigns/${campaign.id}/contacts`}>Manage contacts</Link>}
    </form>
  );
}
