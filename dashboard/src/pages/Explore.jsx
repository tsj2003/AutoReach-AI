import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client.js";
import { CornerBrackets, HeaderTag } from "../components/gojiberry/index.js";

const STEPS = [
  { id: "research", label: "Research your company" },
  { id: "competitors", label: "Explore competitors" },
  { id: "campaigns", label: "Define campaigns" },
  { id: "customers", label: "Find potential customers" },
  { id: "people", label: "Find decision makers" },
  { id: "emails", label: "Write emails" },
];

const KEYWORD_NOISE = new Set([
  "what", "sell", "who", "buys", "buy", "it", "market", "the", "and", "for", "with", "your", "from", "this", "that",
]);

function usefulKeywords(list) {
  return (list || []).filter((word) => {
    const text = String(word || "").trim();
    return text.length > 3 && !KEYWORD_NOISE.has(text.toLowerCase());
  });
}

function shortText(value, max = 160) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1).trim()}…`;
}

function domainLabel(raw) {
  const text = (raw || "").trim();
  if (!text) return "";
  try {
    const withScheme = text.includes("://") ? text : `https://${text}`;
    return new URL(withScheme).hostname.replace(/^www\./, "");
  } catch (_) {
    return text.replace(/^https?:\/\//, "").split("/")[0];
  }
}

function emailFromAnswers(template, sells, buyersWho, market) {
  const generic = String(template || "").includes("book more qualified meetings");
  if (!generic || !String(sells || "").trim()) return template || "";
  const who = String(buyersWho || "").trim();
  const where = String(market || "").trim();
  const audience = who ? ` has ${who}` : "";
  const place = where ? ` in ${where}` : "";
  return (
    `Hi {first_name},\n\n${String(sells).trim()}\n\n` +
    `I am writing because {company}${audience}${place}.\n\n` +
    `Open to a short note on whether this is relevant?`
  );
}

function fillTemplate(template, person) {
  const map = {
    first_name: person?.first_name || "",
    last_name: person?.last_name || "",
    company: person?.company || person?.company_name || "",
    title: person?.title || "",
  };
  return String(template || "").replace(
    /\{\{\s*(first_name|last_name|company|title)\s*\}\}|\{\s*(first_name|last_name|company|title)\s*\}/g,
    (_, doubled, single) => map[doubled || single] || "",
  );
}

function segmentsFromDraft(draft) {
  const titles = Array.isArray(draft?.job_titles)
    ? draft.job_titles
    : Array.isArray(draft?.target_job_titles)
      ? draft.target_job_titles
      : [];
  const pain = draft?.client_cure || (Array.isArray(draft?.pain_points) ? draft.pain_points[0] : "") || "";
  const criteria = [draft?.icp_description].filter(Boolean);
  if (!titles.length) {
    return [{
      id: "buyers",
      name: "Your buyers",
      titles: [],
      pain,
      criteria,
    }];
  }
  return titles.slice(0, 6).map((title, index) => ({
    id: `seg-${index}`,
    name: title,
    titles: [title],
    pain,
    criteria,
  }));
}

function companiesFromPeople(people) {
  const byCompany = new Map();
  for (const person of people) {
    const name = person.company || person.company_name || "Unknown company";
    const key = (person.company_domain || name).toLowerCase();
    if (!byCompany.has(key)) {
      byCompany.set(key, {
        company: name,
        domain: person.company_domain || "",
        location: person.location || "",
        people: [],
      });
    }
    byCompany.get(key).people.push(person);
  }
  return [...byCompany.values()];
}

export default function Explore() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const initialSite = params.get("website") || "";
  const [website, setWebsite] = useState(initialSite);
  const [describeOpen, setDescribeOpen] = useState(params.get("describe") === "1" && !initialSite);
  const [sells, setSells] = useState("");
  const [buyersWho, setBuyersWho] = useState("");
  const [market, setMarket] = useState("");
  const [phase, setPhase] = useState(initialSite ? "loading" : "ask");
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState(null);
  const [segmentId, setSegmentId] = useState("");
  const [buyers, setBuyers] = useState(null);
  const [selectedKey, setSelectedKey] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [subjectEdit, setSubjectEdit] = useState(null);
  const [bodyEdit, setBodyEdit] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const segments = useMemo(() => segmentsFromDraft(draft), [draft]);
  const segment = segments.find((item) => item.id === segmentId) || segments[0];
  const people = buyers?.people || [];
  const companies = useMemo(() => companiesFromPeople(people), [people]);
  const selected = people.find((person, index) => `${person.full_name}-${index}` === selectedKey) || people[0];

  useEffect(() => {
    if (initialSite) {
      runResearch({ url: initialSite });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function runResearch({ url = "", sells: sell = sells, buyers: who = buyersWho, market: where = market } = {}) {
    setErr("");
      setPhase("loading");
      setDescribeOpen(false);
      setWebsite(url);
    try {
      const data = await api.post("/api/onboarding/analyze-website", {
        url,
        sells: sell,
        buyers: who,
        market: where,
      });
      setDraft(data);
      setSubject(data.subject_template || "quick question, {first_name}");
      setBody(emailFromAnswers(data.body_template || "", sell, who, where));
      const nextSegments = segmentsFromDraft(data);
      setSegmentId(nextSegments[0]?.id || "");
      setPhase("steps");
      setStep(0);
    } catch (e) {
      setErr(e.message || "Could not read that business.");
      setPhase("ask");
    }
  }

  async function loadBuyers(nextSegment = segment) {
    if (!nextSegment) return;
    setBusy(true);
    setErr("");
    try {
      const data = await api.post("/api/onboarding/preview-buyers", {
        job_titles: nextSegment.titles || [],
        industries: draft?.target_industries || draft?.industries || [],
        locations: draft?.target_locations || draft?.countries || (market ? [market] : []),
        search_keywords: draft?.search_keywords || [],
        cap: 20,
      });
      setBuyers(data);
      const first = (data.people || [])[0];
      setSelectedKey(first ? `${first.full_name}-0` : "");
    } catch (e) {
      setErr(e.message || "Buyer search failed.");
      setBuyers({ status: "error", people: [], message: e.message || "Buyer search failed." });
    } finally {
      setBusy(false);
    }
  }

  function go(next) {
    setStep(next);
    if ((next === 3 || next === 4 || next === 5) && !buyers && segment) {
      loadBuyers(segment);
    }
  }

  async function saveCampaign() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const created = await api.post("/api/campaigns", {
        customer_name: draft.company_name || domainLabel(website) || "New campaign",
        offer: draft.offer || draft.summary || sells || "Offer to review",
        icp_description: [segment?.name, draft.icp_description].filter(Boolean).join(". ") || "Buyers to review",
        client_cure: segment?.pain || draft.client_cure || "",
        allowed_signal_types: draft.suggested_signal_types || [],
        target_job_titles: segment?.titles || [],
        target_industries: draft.target_industries || draft.industries || [],
        target_locations: draft.target_locations || draft.countries || [],
        search_keywords: draft.search_keywords || [],
        source_website: website || undefined,
        subject_template: subjectEdit ?? subject,
        body_template: bodyEdit ?? body,
        hitl_threshold: 30,
        personalize_enabled: true,
        reply_mode: "hitl",
        auto_discover_people: true,
        discovery_cap: 20,
        sequence: [{ kind: "EMAIL", channel: "email", wait_days: 0, label: "Email" }],
      });
      try {
        sessionStorage.removeItem("onboarding_website");
        localStorage.removeItem("onboarding_website");
      } catch (_) {}
      if (created?.id) {
        navigate(`/campaigns/${created.id}/contacts`);
        return;
      }
      navigate("/campaigns");
    } catch (e) {
      setErr(e.message || "Could not create the campaign.");
    } finally {
      setBusy(false);
    }
  }

  const host = domainLabel(website);
  const competitors = draft?.competitors || draft?.ignored_companies || [];
  const keywords = usefulKeywords(draft?.search_keywords || []);

  const previewSubject = selected ? (subjectEdit ?? fillTemplate(subject, selected)) : subject;
  const previewBody = selected ? (bodyEdit ?? fillTemplate(body, selected)) : body;

  return (
    <div className="explore-shell">
      <aside className="card" style={{ padding: 14, position: "sticky", top: 12 }}>
        <HeaderTag variant={3} text="DEMO" />
        <h2 style={{ fontSize: 16, margin: "10px 0 4px" }}>{draft?.company_name || host || "Your company"}</h2>
        <p className="muted small">{host}</p>
        <ol style={{ listStyle: "none", padding: 0, margin: "14px 0 0" }}>
          {STEPS.map((item, index) => (
            <li key={item.id} style={{ marginBottom: 8 }}>
              <button
                type="button"
                className="btn small"
                disabled={phase !== "steps" || index > step}
                onClick={() => go(index)}
                style={{ width: "100%", textAlign: "left", fontWeight: index === step ? 700 : 500 }}
              >
                {index < step ? "✓ " : `${index + 1}. `}{item.label}
              </button>
            </li>
          ))}
        </ol>
      </aside>

      <section>
        {err && <div className="error" style={{ marginBottom: 12 }}>{err}</div>}

        {phase === "ask" && !describeOpen && (
          <div className="card" style={{ padding: 22, position: "relative" }}>
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <h1 style={{ marginTop: 0 }}>Paste your website</h1>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runResearch({ url: website });
              }}
              style={{ display: "flex", gap: 8 }}
            >
              <input
                value={website}
                onChange={(e) => setWebsite(e.target.value)}
                placeholder="yourcompany.com"
                style={{ flex: 1 }}
              />
              <button className="gb-dark-btn" type="submit">Find my leads</button>
            </form>
            <button type="button" className="btn small" style={{ marginTop: 12 }} onClick={() => setDescribeOpen(true)}>
              I don't have a website
            </button>
          </div>
        )}

        {phase === "loading" && (
          <div className="card" style={{ padding: 48, textAlign: "center" }}>
            <p style={{ fontSize: 18, margin: 0 }}>Preparing a demo{host ? ` for ${host}` : ""}</p>
            <p className="muted">Reading the site and drafting who would buy. No sample people are added.</p>
          </div>
        )}

        {describeOpen && (
          <div className="card" style={{ padding: 22, marginTop: 12, position: "relative" }}>
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <h2 style={{ marginTop: 0 }}>Tell us about your business</h2>
            <p className="muted">We'll build your campaigns from your answers.</p>
            <label>What do you sell or want to build?<textarea rows="3" value={sells} onChange={(e) => setSells(e.target.value)} /></label>
            <label>Who is your ideal customer?<textarea rows="3" value={buyersWho} onChange={(e) => setBuyersWho(e.target.value)} /></label>
            <label>Which markets or geography?<input value={market} onChange={(e) => setMarket(e.target.value)} /></label>
            <button
              type="button"
              className="gb-dark-btn"
              onClick={() => runResearch({ url: "", sells, buyers: buyersWho, market })}
            >
              Generate my campaigns
            </button>
          </div>
        )}

        {phase === "steps" && draft && (
          <div className="card" style={{ padding: 22, position: "relative" }}>
            <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
            <h1 style={{ marginTop: 0 }}>{STEPS[step].label}</h1>

            {step === 0 && (
              <>
                <p style={{ whiteSpace: "pre-wrap" }}>{draft.description || draft.summary || draft.offer || "The site did not yield a description."}</p>
                <p className="muted small">Employees, funding, and traffic are omitted. Attainly does not invent those figures.</p>
                {keywords.length > 0 && (
                  <p>Keywords: {keywords.join(", ")}</p>
                )}
              </>
            )}

            {step === 1 && (
              <>
                <p><strong>Your product.</strong> {draft.offer || draft.value_proposition || "No offer was extracted."}</p>
                {keywords.length > 0 && <p>How buyers search: {keywords.join(" · ")}</p>}
                {competitors.length > 0 ? (
                  <ul>
                    {competitors.map((name) => <li key={name}>{name}</li>)}
                  </ul>
                ) : (
                  <p>The site did not name competitors. None were added.</p>
                )}
              </>
            )}

            {step === 2 && (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 12 }}>
                {segments.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="card"
                    onClick={() => {
                      setSegmentId(item.id);
                      setBuyers(null);
                    }}
                    style={{
                      textAlign: "left",
                      padding: 14,
                      borderColor: item.id === segment?.id ? "#0A0A0A" : undefined,
                    }}
                  >
                    <strong>{item.name}</strong>
                    {item.pain && <p className="small">{shortText(item.pain)}</p>}
                    {item.criteria[0] && <p className="muted small">{item.criteria[0]}</p>}
                  </button>
                ))}
              </div>
            )}

            {step === 3 && (
              <>
                {busy && <p>Searching companies for {segment?.name}…</p>}
                {!busy && buyers?.status === "not_configured" && <p>{buyers.message}</p>}
                {!busy && buyers && buyers.status !== "not_configured" && companies.length === 0 && (
                  <p>{buyers.message || "No companies came back for this segment."}</p>
                )}
                {companies.length > 0 && (
                  <table className="data">
                    <thead>
                      <tr><th>Company</th><th>People</th><th>Location</th></tr>
                    </thead>
                    <tbody>
                      {companies.map((row) => (
                        <tr key={row.domain || row.company}>
                          <td>{row.company}{row.domain ? <div className="muted small">{row.domain}</div> : null}</td>
                          <td>{row.people.length}</td>
                          <td>{row.location || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </>
            )}

            {step === 4 && (
              <>
                {busy && <p>Finding decision makers…</p>}
                {!busy && people.length === 0 && <p>{buyers?.message || "No decision makers returned."}</p>}
                {people.length > 0 && (
                  <ul style={{ listStyle: "none", padding: 0 }}>
                    {people.map((person, index) => {
                      const key = `${person.full_name}-${index}`;
                      return (
                        <li key={key}>
                          <button type="button" className="btn small" onClick={() => { setSelectedKey(key); setSubjectEdit(null); setBodyEdit(null); }} style={{ marginBottom: 8 }}>
                            <strong>{person.full_name}</strong>
                            {" · "}{person.title || "Title not returned"}
                            {person.company ? ` · ${person.company}` : ""}
                            {" · "}{person.email || "No email found"}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </>
            )}

            {step === 5 && (
              <>
                <p>
                  {selected
                    ? `To ${selected.full_name}${selected.email ? ` <${selected.email}>` : " · no email found"}`
                    : "No buyer returned yet. This stays a template until a real person is found."}
                </p>
                {buyers?.message && !selected && <p className="muted small">{buyers.message}</p>}
                <label>Subject<input value={previewSubject} onChange={(e) => setSubjectEdit(e.target.value)} /></label>
                <label>Email<textarea rows="8" value={previewBody} onChange={(e) => setBodyEdit(e.target.value)} /></label>
                <p className="muted small">Saving creates the campaign and queues a draft. Nothing is sent until you approve it.</p>
                <button type="button" className="gb-dark-btn" disabled={busy} onClick={saveCampaign}>
                  {busy ? "Saving…" : "Save campaign for approval"}
                </button>
              </>
            )}

            {step < 5 && (
              <button type="button" className="gb-dark-btn" style={{ marginTop: 16 }} onClick={() => go(step + 1)}>
                Continue
              </button>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
