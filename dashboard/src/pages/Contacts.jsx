import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import CampaignSteps from "../components/CampaignSteps.jsx";
import { api, apiFetch } from "../api/client.js";
import {
  CornerBrackets,
  GradientPill,
} from "../components/gojiberry/index.js";

function contactError(error) {
  if (error.status === 503 || /API_KEY|AUTOREACH_/.test(error.message)) {
    return "This contact service is unavailable. No new details were confirmed.";
  }
  return error.message;
}

export default function Contacts() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const setup = params.get("setup") === "1";
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const pageRequest = useRef(null);
  const pageLoading = useRef(false);
  const [activeTab, setActiveTab] = useState("contacts");
  const [rows, setRows] = useState([]);
  const [summary, setSummary] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [hasMore, setHasMore] = useState(false);
  const [err, setErr] = useState("");
  const [uploadMsg, setUploadMsg] = useState("");
  const [manual, setManual] = useState({ email: "", full_name: "", company: "", title: "" });
  const [adding, setAdding] = useState(false);

  // Contact details Drawer State
  const [drawerProspect, setDrawerProspect] = useState(null);
  const [waterfallResult, setWaterfallResult] = useState(null);
  const [waterfallBusy, setWaterfallBusy] = useState(false);
  const [batchMsg, setBatchMsg] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const dialog = useRef(null);
  const requestId = useRef(0);

  useEffect(() => {
    if (drawerProspect && !dialog.current?.open) dialog.current?.showModal();
  }, [drawerProspect]);

  // B2B Directory State
  const [dirMode, setDirMode] = useState("leads"); // "leads" | "companies"
  const [dirFilters, setDirFilters] = useState({
    job_title: "", industry: "", company_size: "", tech_stack: "", signal: "",
  });
  const [dirResults, setDirResults] = useState([]);
  const [dirSearching, setDirSearching] = useState(false);
  const [revealedIds, setRevealedIds] = useState({});
  const [dirNotice, setDirNotice] = useState("");
  const [discovery, setDiscovery] = useState(null);
  const [finding, setFinding] = useState(false);
  const [discoveryTimedOut, setDiscoveryTimedOut] = useState(false);

  async function loadSummary(signal) {
    try {
      const data = await api.get(`/api/contacts/summary?campaign_id=${id}`, { signal });
      if (signal?.aborted) return;
      setSummary(data);
      setDiscovery(data.people_discovery || null);
    } catch (e) {
      if (!signal?.aborted) setLoadError(`Couldn’t update contact counts. ${e.message}`);
    }
  }

  async function loadPage(cursor) {
    pageRequest.current?.abort();
    const request = new AbortController();
    pageRequest.current = request;
    pageLoading.current = true;
    setLoading(true);
    setLoadError("");
    const q = new URLSearchParams({ campaign_id: id, limit: "50" });
    if (cursor) q.set("cursor", cursor);
    try {
      const [data] = await Promise.all([
        api.get(`/api/contacts?${q}`, { signal: request.signal }),
        cursor ? null : loadSummary(request.signal),
      ]);
      if (request.signal.aborted) return;
      setRows((prev) => cursor ? [...prev, ...data.data] : data.data);
      setCursor(data.next_cursor);
      setHasMore(data.has_more);
    } catch (e) {
      if (!request.signal.aborted) setLoadError(e.message);
    } finally {
      if (!request.signal.aborted) {
        pageLoading.current = false;
        setLoading(false);
      }
    }
  }

  useEffect(() => {
    loadPage(null);
    return () => pageRequest.current?.abort();
  }, [id]);

  const discoveryStatus = discovery?.status || "";
  const discoveryUpdatedAt = Date.parse(discovery?.updated_at || "");
  const discoveryStale =
    ["queued", "running"].includes(discoveryStatus) &&
    Number.isFinite(discoveryUpdatedAt) && Date.now() - discoveryUpdatedAt > 3 * 60 * 1000;
  const discoveryBusy =
    finding ||
    (!discoveryTimedOut &&
      !discoveryStale &&
      (discoveryStatus === "queued" || discoveryStatus === "running"));
  const waitingForAutoLeads = discoveryBusy && !finding;

  useEffect(() => {
    setDiscoveryTimedOut(false);
  }, [id]);

  useEffect(() => {
    if (!waitingForAutoLeads) return undefined;
    const timer = setInterval(() => {
      if (!document.hidden && !pageLoading.current) loadPage(null);
    }, 5000);
    const stop = setTimeout(() => {
      clearInterval(timer);
      setDiscoveryTimedOut(true);
    }, 240000);
    return () => {
      clearInterval(timer);
      clearTimeout(stop);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waitingForAutoLeads, id]);

  async function findBuyers() {
    setFinding(true);
    setDiscoveryTimedOut(false);
    setErr("");
    try {
      const res = await api.post(`/api/campaigns/${id}/discover-people`, {});
      setDiscovery(res.people_discovery || res.discovery?.people_discovery || res.discovery || discovery);
      loadPage(null);
    } catch (e) {
      setErr(contactError(e));
    } finally {
      setFinding(false);
    }
  }

  async function upload(e) {
    const file = e.target.files[0];
    if (!file) return;
    e.target.value = "";
    setErr("");
    setUploading(true);
    setUploadMsg("Uploading…");
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await apiFetch(`/api/contacts/upload?campaign_id=${id}`, { method: "POST", body: fd });
      setUploadMsg(
        `Loaded ${res.loaded}, skipped ${res.skipped_invalid_email} invalid, ${res.skipped_duplicates} duplicate and ${res.skipped_existing} existing contacts.`
      );
      loadPage(null);
    } catch (e) {
      setUploadMsg("");
      setErr(e.message);
    } finally {
      setUploading(false);
    }
  }

  async function addManual(e) {
    e.preventDefault();
    setAdding(true);
    setErr("");
    try {
      await api.post("/api/contacts", { campaign_id: id, ...manual, email: manual.email.trim() });
      setManual({ email: "", full_name: "", company: "", title: "" });
      loadPage(null);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setAdding(false);
    }
  }

  async function runWaterfallEnrichment(prospect, mode = "email") {
    const current = ++requestId.current;
    setDrawerProspect(prospect);
    setWaterfallBusy(true);
    setWaterfallResult(null);
    try {
      const endpoint = `/api/enrichment/prospect/${prospect.id}${mode === "phone" ? "/phone" : ""}`;
      const res = await api.post(endpoint, mode === "phone" ? {} : { required_fields: ["email"] });
      if (requestId.current !== current) return;
      setWaterfallResult({ ...res, mode });
      if (res.persisted) {
        const latest = await api.get(`/api/contacts/${prospect.id}`);
        setRows((currentRows) => currentRows.map((p) => p.id === latest.id ? latest : p));
        loadSummary();
      }
    } catch (e) {
      if (requestId.current === current) setWaterfallResult({ ok: false, message: contactError(e) });
    } finally {
      if (requestId.current === current) setWaterfallBusy(false);
    }
  }

  async function runBatchEnrichment() {
    setBatchBusy(true);
    setBatchMsg("");
    setErr("");
    let processed = 0;
    let verified = 0;
    let updated = 0;
    try {
      for (let i = 0; i < rows.length; i += 50) {
        setBatchMsg(`Checking emails · ${processed} of ${rows.length} processed…`);
        const res = await api.post("/api/enrichment/batch", {
          campaign_id: id, prospect_ids: rows.slice(i, i + 50).map((r) => r.id),
        });
        processed += res.processed_count;
        verified += res.verified_count;
        updated += res.enriched_count;
      }
      setBatchMsg(`Processed ${processed} of ${rows.length} displayed contacts. Saved ${updated} results. ${verified} verified by a provider.`);
    } catch (e) {
      setBatchMsg("");
      setErr(`Email check stopped. ${processed} of ${rows.length} confirmed processed. ${contactError(e)}`);
    } finally {
      if (updated) loadPage(null);
      setBatchBusy(false);
    }
  }

  async function searchDirectory(e) {
    e.preventDefault();
    setDirSearching(true);
    setDirNotice("");
    try {
      const filters = {
        industry: dirFilters.industry.trim() || undefined,
        employee_range: dirFilters.company_size.trim() || undefined,
        technology: dirFilters.tech_stack.trim() || undefined,
        signal: dirFilters.signal || undefined,
      };
      const res = dirMode === "companies"
        ? await api.get(`/api/directory/companies/search?${new URLSearchParams(Object.entries(filters).filter(([, v]) => v))}`)
        : await api.post("/api/directory/leads/search", { ...filters, title: dirFilters.job_title.trim() || undefined });
      setDirResults(res.items || []);
      if (!res.items?.length) setDirNotice("No matching records. Change the filters or import a CSV.");
    } catch (e) {
      setDirResults([]);
      setDirNotice(`Search failed. ${e.message}`);
    } finally {
      setDirSearching(false);
    }
  }

  async function importLead(lead) {
    if (!lead.email || revealedIds[lead.id]) return;
    setRevealedIds((prev) => ({ ...prev, [lead.id]: "saving" }));
    try {
      const created = await api.post("/api/contacts", {
        campaign_id: id, email: lead.email, full_name: lead.full_name,
        company: lead.company_name || lead.company, title: lead.title,
      });
      setRevealedIds((prev) => ({ ...prev, [lead.id]: "imported" }));
      setDirNotice(`Imported ${created.email} into campaign contacts.`);
      loadPage(null);
    } catch (ex) {
      setRevealedIds((prev) => ({ ...prev, [lead.id]: null }));
      setDirNotice(`Import failed. ${ex.message}`);
    }
  }

  return (
    <div className="contact-workspace">
      {setup && <CampaignSteps current={2} id={id} />}
      <div className="page-head">
        <div>
          <h1>{setup ? "Add contacts" : "Contacts"}</h1>
          <p className="muted">Only add people you have permission to email. Adding a contact does not send a message.</p>
        </div>
        <div className="actions">
          {setup ? (
            <>
              <Link className="btn" to={`/campaigns/${id}/edit`}>Edit message</Link>
              {uploading || adding ? (
                <button className="btn primary" disabled>Saving contacts…</button>
              ) : (
                <Link className="btn primary" to={`/campaigns/${id}?setup=1`}>Review campaign</Link>
              )}
            </>
          ) : <Link className="btn" to={`/campaigns/${id}`}>Back to campaign</Link>}
        </div>
      </div>
      {loadError && (
        <div role="alert" className="error">{loadError} <button className="btn" onClick={() => loadPage(null)}>Retry</button></div>
      )}
      {err && <div role="alert" className="error">{err}</div>}
      {summary?.market_campaign && <p className="notice">
        Use the <Link to={`/campaigns/${id}`}>campaign shortlist</Link> to link contacts to a segment.
        Contacts added here stay outside the segment results.
      </p>}
      {batchMsg && <div role="status" className="notice" style={{ marginBottom: 14 }}>{batchMsg}</div>}

      {/* Tabs: Campaign Contacts vs B2B Lead & Company Directory */}
      {activeTab === "directory" && discoveryStatus && (
        <p role="status" className="notice">
          {discoveryBusy ? "Searching…" : discoveryStatus === "not_configured"
            ? "Campaign search is unavailable here. You can still search the stored directory."
            : discoveryStatus === "needs_icp"
              ? "The campaign has no search criteria. Filter the directory below."
              : discoveryStatus === "complete" ? `Added ${discovery.created ?? 0} campaign matches.`
                : "No new matches. Use the filters below or add a contact manually."}
        </p>
      )}
      <div className="gb-tabs">
        <button
          type="button"
          className={`gb-tab ${activeTab === "contacts" ? "active" : ""}`}
          aria-pressed={activeTab === "contacts"}
          onClick={() => setActiveTab("contacts")}
        >
          <CornerBrackets variant="diagonal" size={6} color={activeTab === "contacts" ? "#FFF" : "#0A0A0A"} offset={-1} />
          Campaign contacts{summary ? ` (${summary.total})` : ""}
        </button>
        <button
          type="button"
          className={`gb-tab ${activeTab === "directory" ? "active" : ""}`}
          aria-pressed={activeTab === "directory"}
          onClick={() => setActiveTab("directory")}
        >
          <CornerBrackets variant="diagonal" size={6} color={activeTab === "directory" ? "#FFF" : "#0A0A0A"} offset={-1} />
          Lead directory
        </button>
      </div>

      {activeTab === "contacts" && (
        <>
          {discoveryBusy && (
            <div className="notice" style={{ marginBottom: 14 }}>
              Searching for contacts using the saved campaign criteria…
            </div>
          )}
          {(discoveryTimedOut || discoveryStale) && !discoveryBusy && discoveryStatus !== "complete" && (
            <div className="notice" style={{ marginBottom: 14, background: "#FFF6E8", border: "1px solid #E8C48A" }}>
              The contact search took too long. Retry from the directory or import your list.
            </div>
          )}
          {["empty", "needs_icp", "not_configured", "error"].includes(discoveryStatus) && !discoveryBusy && (
            <div className="notice" style={{ marginBottom: 14, background: "#FFF6E8", border: "1px solid #E8C48A" }}>
              {discoveryStatus === "not_configured"
                ? "Search is unavailable in this workspace. Add contacts manually or import a CSV."
                : discoveryStatus === "needs_icp" ? "Add target job titles or keywords to run a campaign search."
                : "No new contacts were found. You can import a CSV instead."}
            </div>
          )}
          {discoveryStatus === "complete" && (
            <div className="notice notice-good" style={{ marginBottom: 14 }}>
              {discovery?.message || `Added ${discovery?.created ?? 0} campaign matches.`}
              {!discovery?.message && (discovery?.with_email ?? 0) > 0
                ? ` ${discovery.with_email} have an email.`
                : ""}
            </div>
          )}
          <div className="card import-panel">
            <h2>Import a CSV</h2>
            <p className="muted">Include an <code>email</code> column. You can add <code>name</code>, <code>company</code> and <code>title</code>.</p>
            <label htmlFor="csv-file" className="input-label">Contact list</label>
            <input id="csv-file" type="file" accept=".csv,text/csv" onChange={upload} disabled={uploading || adding || batchBusy} />
            {uploadMsg && <div className="notice" role="status">{uploadMsg}</div>}
          </div>

          <div className="card import-panel">
            <h2>Add one contact</h2>
            <form className="form" onSubmit={addManual}>
              <div className="row2">
                <label>Email
                  <input type="email" required value={manual.email}
                    onChange={(e) => setManual({ ...manual, email: e.target.value })} />
                </label>
                <label>Name
                  <input value={manual.full_name}
                    onChange={(e) => setManual({ ...manual, full_name: e.target.value })} />
                </label>
                <label>Company
                  <input value={manual.company}
                    onChange={(e) => setManual({ ...manual, company: e.target.value })} />
                </label>
                <label>Title
                  <input value={manual.title}
                    onChange={(e) => setManual({ ...manual, title: e.target.value })} />
                </label>
              </div>
              <button className="btn" disabled={adding || uploading || batchBusy}>{adding ? "Adding…" : "Add contact"}</button>
            </form>
          </div>
          <div className="section-head">
            <h2>Recipients</h2>
            {rows.length > 0 && <button type="button" className="btn" onClick={runBatchEnrichment} disabled={batchBusy || loading || uploading || adding}>
              {batchBusy ? "Checking…" : `Check ${rows.length} displayed emails`}
            </button>}
          </div>
          {loading && <p role="status">Loading contacts…</p>}
          {summary && <p className="muted">{summary.with_email} of {summary.total} contacts have email addresses. Verification is shown separately.</p>}
          {!rows.length && !loading && !loadError && !discoveryBusy && <p className="card muted">Add a contact or import a CSV with an email column.</p>}
          {rows.length > 0 && <div className="scroll-table" role="region" aria-label="Campaign contacts" tabIndex={0}>
          <table className="data">
            <thead>
              <tr>
                <th>Email</th>
                <th>Name</th>
                <th>Company</th>
                <th>LinkedIn</th>
                <th>{summary?.market_campaign ? "Segment" : "Fit score"}</th>
                <th>{summary?.market_campaign ? "Permission source" : "Signals"}</th>
                <th>Status</th>
                <th>Contact details</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const stack = p.signal_stack;
                const types = stack?.evidence?.map((e) => e.signal_type).join(", ");
                const icpFit = p.scoring ?? "—";
                const signalWarmth = p.intent_scoring ?? "—";
                const totalScore = p.total_scoring ?? "—";
                return (
                  <tr key={p.id}>
                    <td>
                      {p.email ? (
                        <div>
                          <span>{p.email}</span>
                          <div>
                            <span className="muted small">
                              {p.email_verification === "verified" && p.email_provider
                                ? `Verified by ${p.email_provider}` : "Unverified"}
                            </span>
                          </div>
                        </div>
                      ) : (
                        <span className="muted">no email</span>
                      )}
                    </td>
                    <td>
                      <strong>{p.full_name || "—"}</strong>
                      {p.title && <div className="muted small">{p.title}</div>}
                    </td>
                    <td>{p.company || "—"}</td>
                    <td>
                      {p.linkedin_url ? (
                        <a href={p.linkedin_url} target="_blank" rel="noreferrer">
                          Profile
                        </a>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    {summary?.market_campaign ? <>
                      <td>{p.market_segment || "Unlinked"}</td>
                      <td>{p.permission_source || "Not recorded"}</td>
                    </> : <>
                    <td>
                      <GradientPill variant="peach">{totalScore}</GradientPill>
                      <div className="muted small">
                        Fit {icpFit} · Intent {signalWarmth}
                      </div>
                    </td>
                    <td>
                      {stack?.evidence?.length ? (
                        <span title={stack.evidence.map((e) => e.summary).join("\n")}>
                          {stack.depth} signal{stack.depth === 1 ? "" : "s"} · score {stack.score}
                          <div className="muted">{types}</div>
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    </>}
                    <td>
                      <span className={`pill pill-${p.status}`}>{p.status === "delivery_review" ? "Review delivery" : p.status}</span>
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="btn small"
                          onClick={() => runWaterfallEnrichment(p, "email")}
                        >
                          Check email
                        </button>
                        <button
                          type="button"
                          className="btn small"
                          onClick={() => runWaterfallEnrichment(p, "phone")}
                        >
                          Phone
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>}
          {hasMore && (
            <button className="btn" disabled={loading || batchBusy} onClick={() => loadPage(cursor)}>
              Load more
            </button>
          )}
        </>
      )}

      {/* ─── B2B LEAD & COMPANY DIRECTORY TAB ─────────────────────────────── */}
      {activeTab === "directory" && (
        <div className="card" style={{ position: "relative" }}>
          <CornerBrackets variant="all" size={7} color="#0A0A0A" offset={-1} />
          <div className="section-head">
            <div>
              <h2>Search the directory</h2>
              <p className="muted small">
                Search stored records. Import only contacts you have permission to email.
              </p>
            </div>
            <div className="actions">
              <button
                type="button"
                className={`btn small ${dirMode === "leads" ? "primary" : ""}`}
                disabled={dirSearching} onClick={() => {setDirResults([]); setDirMode("leads"); setDirNotice("");}}
              >
                People
              </button>
              <button
                type="button"
                className={`btn small ${dirMode === "companies" ? "primary" : ""}`}
                disabled={dirSearching} onClick={() => {setDirResults([]); setDirMode("companies"); setDirNotice("");}}
              >
                Companies
              </button>
            </div>
          </div>

          <div className="actions">
            {discoveryStatus !== "not_configured" && (
              <button type="button" className="btn" onClick={findBuyers} disabled={discoveryBusy}>
                {discoveryBusy ? "Searching…" : "Search and add campaign matches"}
              </button>
            )}
          </div>
          {dirNotice && <div role="status" className="notice" style={{ marginBottom: 12 }}>{dirNotice}</div>}

          <form className="form" onSubmit={searchDirectory} style={{ marginBottom: 18 }}>
            <div className="row3">
              {dirMode === "leads" && <label>
                Job title
                <input
                  value={dirFilters.job_title}
                  onChange={(e) => setDirFilters({ ...dirFilters, job_title: e.target.value })}
                  placeholder="Head of Sales"
                />
              </label>}
              <label>
                Industry
                <input
                  value={dirFilters.industry}
                  onChange={(e) => setDirFilters({ ...dirFilters, industry: e.target.value })}
                  placeholder="B2B SaaS"
                />
              </label>
              <label>
                Company Size
                <input
                  value={dirFilters.company_size}
                  onChange={(e) => setDirFilters({ ...dirFilters, company_size: e.target.value })}
                  placeholder="11-50"
                />
              </label>
            </div>
            <div className="row3" style={{ alignItems: "end" }}>
              <label>
                Technologies Used
                <input
                  value={dirFilters.tech_stack}
                  onChange={(e) => setDirFilters({ ...dirFilters, tech_stack: e.target.value })}
                  placeholder="HubSpot"
                />
              </label>
              <label>
                Signal
                <input value={dirFilters.signal} placeholder="Hiring"
                  onChange={(e) => setDirFilters({ ...dirFilters, signal: e.target.value })} />
              </label>
              <button type="submit" className="btn primary" disabled={dirSearching}>
                {dirSearching ? "Searching…" : "Search directory"}
              </button>
            </div>
          </form>

          {dirResults.length > 0 && (
            <div className="scroll-table" role="region" aria-label="Directory matches" tabIndex={0}>
              <table className="data">
                <thead><tr>
                  <th>Company</th><th>Location</th>
                  {dirMode === "leads" ? <><th>Contact</th><th>Email</th><th>Action</th></> : <><th>Domain</th><th>Industry</th></>}
                </tr></thead>
                <tbody>
                  {dirResults.map((lead) => (
                    <tr key={lead.id}>
                      <td>{lead.company_name || lead.company || lead.name || "—"}</td>
                      <td>{lead.location || "—"}</td>
                      {dirMode === "leads" ? <>
                        <td>{lead.full_name || "—"}<div className="muted small">{lead.title}</div></td>
                        <td>{lead.email || "No address"}</td>
                        <td><button className="btn small" disabled={!lead.email || Boolean(revealedIds[lead.id])}
                                    onClick={() => importLead(lead)}>
                          {revealedIds[lead.id] === "imported" ? "Imported" : revealedIds[lead.id] ? "Saving…" : "Add contact"}
                        </button></td>
                      </> : <><td>{lead.domain}</td><td>{lead.industry}</td></>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {drawerProspect && (
        <dialog ref={dialog} className="evidence-dialog" aria-labelledby="evidence-heading"
          onClose={() => { requestId.current++; setDrawerProspect(null); }}>
          <div className="section-head">
            <h2 id="evidence-heading">Contact details</h2>
            <button className="btn" onClick={() => dialog.current.close()}>Close</button>
          </div>
          <h3>{drawerProspect.full_name || drawerProspect.email}</h3>
          <p className="muted">{[drawerProspect.title, drawerProspect.company].filter(Boolean).join(" · ")}</p>
          {waterfallBusy && <p role="status">Checking available sources…</p>}
          {!waterfallBusy && waterfallResult && (
            waterfallResult.ok === false ? <p className="error" role="alert">{waterfallResult.message}</p> :
            <>
              <p role="status">{waterfallResult.message ||
                (waterfallResult.mode === "phone"
                  ? (waterfallResult.fields?.phone ? "Company number. Confirm who answers before relying on it." : "No sourced phone number found.")
                  : waterfallResult.verification_status === "verified"
                    ? `Provider verified ${waterfallResult.fields?.email}.`
                    : "No independent mailbox verification.")}</p>
              {waterfallResult.fields?.email && <p><strong>Email</strong> {waterfallResult.fields.email}</p>}
              {waterfallResult.fields?.phone && <p><strong>Phone</strong> {waterfallResult.fields.phone}</p>}
              {waterfallResult.provider_used && <p><strong>Source</strong> {waterfallResult.provider_used}</p>}
              {waterfallResult.providers_attempted?.length > 0 &&
                <p className="muted small">Checked {waterfallResult.providers_attempted.join(", ")}</p>}
            </>
          )}
        </dialog>
      )}
    </div>
  );
}
