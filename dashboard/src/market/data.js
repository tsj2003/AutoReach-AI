import { records, supportedEmail } from "../handoff/check.js";

const region = new Intl.DisplayNames(["en"], { type: "region" });
const clean = (s) => String(s ?? "").trim().replace(/\s+/g, " ");
const lower = (s) => clean(s).toLowerCase();
export const words = (s) => lower(s).normalize("NFD").replace(/\p{M}/gu, "")
  .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const ensure = (condition, text) => { if (!condition) throw new Error(text); };
const iso = (seconds) => new Date(seconds * 1000).toISOString().slice(0, 10);
const uniq = (xs) => [...new Set(xs.filter(Boolean))];
const optional = (value) => clean(value) || null;
const safeText = (s) => s.length <= 180 && !/[\x00-\x1f\x7f{}<>]/.test(s);
const byName = (a, b) => a.localeCompare(b, "en");
export const idOf = (row) => row.source + ":" + row.key;
export const day = (now) => new Date(now).toISOString().slice(0, 10);
export const fmtDate = (date) => date ? new Date(date).toLocaleDateString("en-GB",
  { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "No date";

function prepare(row) {
  // An address ending in .ai or .us says nothing about an industry or country.
  const publicIndex = row.source === "cordis" || row.source === "technology";
  const facts = [row.title, row.description, ...row.topics];
  const evidence = publicIndex ? row.topics : facts;
  return { ...row, text: " " + words([row.name, ...facts].join(" ")) + " ",
    sectorText: " " + evidence.map(words).join(" | ") + " " };
}

export function projects(data) {
  ensure(data?.format === 1 && data.links?.length, "The EU project index is unavailable.");
  return data.links.map(([key, project, small, role]) => {
    const [name, country, domain] = data.companies[key];
    const [title, date, start, end, topics] = data.projects[project];
    return prepare({
      key, name, source: "cordis", project, domain, small, title, date, start, end, role,
      topics, locations: [region.of(country)], url: "https://cordis.europa.eu/project/id/" + project,
    });
  });
}

export function jobs(items) {
  const seen = new Set();
  return items.filter((item) => !seen.has(item.url) && seen.add(item.url)).map((item) => prepare({
    key: item.key, name: item.name, title: item.title, source: "hiring", url: item.url,
    date: iso(item.updated), updated: item.updated, expires: item.expires, locations: item.locations,
    topics: uniq(item.topics.map((s) => s.replace(/-/g, " "))).slice(0, 8),
  }));
}

export const roleLabels = { any: "Any listed role", P169: "CEO", P112: "Founder", P488: "Chair" };

export function technologyFilters(filters) {
  const names = { ceo: "P169", ceos: "P169", founder: "P112", founders: "P112", chairperson: "P488",
    chairpersons: "P488", chair: "P488", chairs: "P488" };
  const parts = filters.terms.split(" ");
  const leaders = [...new Set(parts.filter(p => Object.hasOwn(names, p)).map(p => names[p]))];
  if (leaders.length > 1) throw new Error("Search one listed role at a time, or use Any listed role in Filters.");
  if (!leaders.length) return filters;
  return { ...filters, leadership: leaders[0], terms: parts.filter(p => !Object.hasOwn(names, p)).join(" ") };
}

function leaders(data, key) {
  const names = new Map();
  for (const [prop, id, name] of data.leadership?.claims?.[key] || []) {
    if (!["P169", "P112", "P488"].includes(prop) || !/^Q\d+$/.test(id) || typeof name !== "string") continue;
    if (!names.has(id)) names.set(id, {id, name, roles: []});
    names.get(id).roles.push(prop);
  }
  return [...names.values()];
}

export function technology(data) {
  ensure(data?.format === 1 && Object.keys(data.companies || {}).length, "The technology directory is unavailable.");
  return Object.entries(data.companies).map(([key, [name, domain, countries, sectors, types]]) => prepare({
    key, name, domain, source: "technology", url: "https://www.wikidata.org/wiki/" + key,
    leaders: leaders(data, key), rolesAsOf: data.leadership?.asOf,
    title: types.join(", "), topics: uniq([...sectors, ...types]), locations: countries.map((c) => region.of(c)),
  }));
}

export const columns = "company,domain,industry,country,employees,signal,signal_date,email,full_name,title,unsubscribed";
const fields = new Set(columns.split(","));
const aliases = { name: "full_name", company_domain: "domain", location: "country", segment: "industry",
  employee_count: "employees", email_address: "email", is_unsubscribed: "unsubscribed", job_title: "title" };

function normalDomain(raw) {
  const domain = lower(raw).replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];
  ensure(domain.length <= 180 && supportedEmail("x@" + domain), "Check the domain format.");
  return domain;
}

// Read only the supported columns. Never infer consent from the absence of an opt-out flag.
export function readSheet(text) {
  const csv = records(text.replace(/^\uFEFF/, ""));
  const header = csv.next().value?.map((s) => {
    const key = lower(s).replace(/[ -]+/g, "_");
    return Object.hasOwn(aliases, key) ? aliases[key] : key;
  });
  ensure(header?.includes("company"), "Include a company column in your CSV.");
  ensure(new Set(header).size === header.length, "Use each column only once.");
  const unknown = header.filter((key) => !fields.has(key));
  ensure(!unknown.length, "Unrecognized column “" + unknown[0]?.slice(0, 40) + "”. Use the template so no opt-out rule is ignored.");
  const rows = [], stops = new Set(), contacts = new Map(), domains = new Map(), names = new Map();
  const add = (map, value, key) => {
    if (!value) return;
    if (!map.has(value)) map.set(value, new Set());
    map.get(value).add(key);
  };
  const byKey = new Map(), domainByKey = new Map();
  for (const cells of csv) {
    const number = rows.length + 2;
    ensure(number <= 10001, "The file has more than 10,000 rows. Use a smaller export.");
    try {
      ensure(cells.length === header.length, "The column count does not match the headings.");
      const c = Object.fromEntries(header.map((h, i) => [h, clean(cells[i])]));
      const name = c.company, email = lower(c.email), flag = lower(c.unsubscribed);
      ensure(name && safeText(name) && !name.includes("@"), "Provide a company name up to 180 characters.");
      ensure(!email || supportedEmail(email), "Check the email address.");
      const stop = ["yes", "true", "1"].includes(flag);
      ensure(stop || ["no", "false", "0"].includes(flag) || !header.includes("unsubscribed") || (!flag && !email),
        "Use yes or no for unsubscribed.");
      ensure(!stop || email, "An opt-out needs an email address.");
      if (stop) stops.add(email);
      const domain = c.domain ? normalDomain(c.domain) : "";
      const identity = domain ? "domain:" + domain : "name:" + lower(name);
      if (!byKey.has(identity)) byKey.set(identity, String(number));
      const key = byKey.get(identity);
      if (domain) domainByKey.set(key, domain);
      add(domains, domain, key);
      add(names, lower(name), key);
      const size = c.employees ? Number(c.employees) : null;
      ensure(!c.employees || (/^\d{1,8}$/.test(c.employees) && size > 0), "Use a positive whole employee count.");
      const date = c.signal_date || "";
      ensure(!date || (/^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date)) && day(date) === date),
        "Use a real date in YYYY-MM-DD format.");
      ensure([c.industry, c.country, c.full_name, c.title].every((s) => !s || safeText(s)), "Check the text fields.");
      ensure(!c.signal || c.signal.length <= 360, "Keep the signal under 361 characters.");
      if (email) {
        if (!contacts.has(key)) contacts.set(key, new Map());
        contacts.get(key).set(email, { email, name: optional(c.full_name), title: optional(c.title) });
      }
      const country = c.country || "";
      const place = /^[A-Za-z]{2}$/.test(country) ? region.of(country.toUpperCase().replace(/^UK$/, "GB")) : country;
      rows.push(prepare({ key, name, domain, source: "csv", size, date, number,
        title: c.signal || "", description: c.title || "", locations: [place].filter(Boolean),
        topics: c.industry ? [c.industry] : [],
      }));
    } catch (e) {
      throw new Error("CSV record " + number + " · " + e.message);
    }
  }
  ensure(rows.length, "This CSV has no company records.");
  return { rows, stops, contacts, domains, names, domainByKey, companies: byKey.size };
}

export function matchesFor(sheet, row) {
  if (!sheet) return [];
  let key = row.key;
  if (row.source !== "csv") {
    const choices = sheet.domains.get(row.domain) || sheet.names.get(lower(row.name));
    if (choices?.size !== 1) return [];
    [key] = choices;
    if (row.domain && !sheet.domains.has(row.domain) && sheet.domainByKey.has(key)) return [];
  }
  return Array.from(sheet.contacts.get(key)?.values() || [], (c) => {
    const contact = { ...c, held: sheet.stops.has(c.email) };
    // Never infer identity from a company name or give a match permission to send.
    if (!contact.held && c.name && row.domain && sheet.domainByKey.get(key) === row.domain) {
      const people = row.leaders?.filter(p => lower(p.name) === lower(c.name));
      if (people?.length === 1) contact.listed = people[0].roles.map(p => roleLabels[p]).join(", ");
    }
    return contact;
  });
}

export const initialFilter = { terms: "", exclude: "", place: "", window: "", small: false,
  segment: "", min: "", max: "", coverage: "", leadership: "", order: "evidence" };
const places = {
  us: "United States", usa: "United States", uk: "United Kingdom", britain: "United Kingdom",
  uae: "United Arab Emirates", "united states of america": "United States",
};
const regionNames = ["US", "GB", "IN", "DE", "CA", "AU", "FR", "ES", "IT", "NL", "SE", "JP", "BR",
  "PL", "SG", "AE", "CN", "CH", "FI", "PT", "ZA", "MX", "IE", "DK", "AT"].map((code) => region.of(code));
const fillers = new Set("i want me show find looking for search please companies company firms firm businesses teams team organizations organisations who which that are is in based from the with on and of at doing working projects project a an".split(" "));

const aliasesByWord = { ai: "artificial intelligence", ml: "machine learning", iot: "internet of things",
  saas: "software as a service", b2b: "business to business", b2c: "business to consumer",
  fintech: "financial technology" };

// Extract whole hostnames before normalizing dots, stop words and country names.
function parts(raw) {
  const sites = [], other = [];
  for (const term of lower(raw).split(/[\s,;]+/)) {
    if (/^u\.(s(\.a)?|k)\.?$/.test(term)) {
      other.push(term.replaceAll(".", ""));
      continue;
    }
    const site = term.replace(/^https?:\/\//, "").replace(/^www\./, "").replace(/[/?.!]+$/, "");
    if (/^(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}$/.test(site)) sites.push(site);
    else other.push(term);
  }
  let text = " " + words(other.join(" ")) + " ";
  for (const [short, full] of Object.entries(aliasesByWord)) text = text.replaceAll(" " + full + " ", " " + short + " ");
  return { text, sites };
}

export function splitExclusions(brief) {
  return clean(brief).split(/(?:^|[\s,;])(?:excluding|except|exclude|without)(?=[\s,;:]|$)/i);
}

export function interpret(brief, available) {
  const out = { ...initialFilter };
  const [include, ...omit] = splitExclusions(brief);
  let { text, sites } = parts(include);
  const negative = parts(omit.join(" "));
  out.exclude = [negative.text.trim(), ...negative.sites].filter(Boolean).join(" ");
  const remove = (regex) => {
    if (!regex.test(text)) return false;
    text = text.replace(regex, " ");
    return true;
  };
  if (remove(/\b(starting soon|starting in the next 90 days|upcoming|starting)\b/)) out.window = "soon";
  if (remove(/\b(in the )?(past |last )30 days\b/)) out.window = "30";
  if (remove(/\b(in the )?(past |last )90 days\b/)) out.window = "90";
  out.small = remove(/\b(sme|smes)\b/);
  text = text.replace(/\b(\d{1,8}) (?:to )?(\d{1,8}) (?:employees|people|staff)\b/, (_, a, b) => {
    out.min = a;
    out.max = b;
    return " ";
  });
  const labels = [...Object.entries(places), ...uniq([...regionNames, ...available]).map((name) => [words(name), name])];
  const place = labels.sort(([a], [b]) => b.length - a.length).find(([term]) => text.includes(" " + term + " "));
  if (place) {
    out.place = place[1];
    text = text.replace(" " + place[0] + " ", " ");
  }
  out.terms = [...text.split(" ").filter((s) => s && !fillers.has(s)), ...sites].join(" ");
  return out;
}

function tokens(raw) {
  const { sites, text } = parts(raw);
  return [...text.split(" ").filter(Boolean), ...sites];
}
function has(row, token) {
  if (token.includes(".")) return row.domain === token;
  if (!Object.hasOwn(aliasesByWord, token)) return row.text.includes(" " + token + " ");
  const evidence = row.sectorText ?? row.text;
  return evidence.includes(" " + token + " ") || evidence.includes(" " + aliasesByWord[token] + " ");
}
function matchReason(row, terms) {
  if (!terms.length) return "";
  if (terms.includes(row.domain)) return "Exact domain · " + row.domain;
  const relevant = row.topics.filter((t) => terms.some((term) => has({ text: " " + words(t) + " " }, term)));
  if (relevant.length) return (row.source === "cordis" ? "Project topic" : "Matched topic") + " · " + relevant.join(", ");
  if (terms.every((term) => has({ text: " " + words(row.name) + " " }, term))) return "Company name match";
  return row.source === "cordis" ? "Match in company or project name" : "Match in record details";
}

export function search(rows, filters, now, sheet = null) {
  const today = day(now);
  const terms = tokens(filters.terms), excluded = tokens(filters.exclude);
  const cut = day(Date.parse(today) - Number(filters.window === "soon" ? -90 : filters.window || 0) * 86400000);
  const all = new Map(), counts = new Map(), base = new Map(), coverage = new Map();
  const ineligible = new Set();
  // A company-wide exclusion survives a different project or repeated CSV row.
  if (excluded.length) {
    for (const row of rows) if (excluded.some((term) => has(row, term))) ineligible.add(idOf(row));
  }
  const result = [];
  const order = (a, b) => filters.window === "soon" ? a.start.localeCompare(b.start) :
    (b.date || "").localeCompare(a.date || "");
  for (const row of rows) {
    if ((row.end && row.end < today) || (row.expires && row.expires * 1000 <= now)) continue;
    if (filters.place && !row.locations.includes(filters.place)) continue;
    if (filters.leadership && !row.leaders?.some(p =>
      filters.leadership === "any" || p.roles.includes(filters.leadership))) continue;
    if (filters.small && !row.small) continue;
    if (filters.min && (!row.size || row.size < Number(filters.min))) continue;
    if (filters.max && (!row.size || row.size > Number(filters.max))) continue;
    if (filters.window === "soon" && !(row.start >= today && row.start <= cut)) continue;
    if (filters.window && filters.window !== "soon" && !(row.date >= cut && row.date <= today)) continue;
    const id = idOf(row);
    if (ineligible.has(id)) continue;
    if (sheet && !coverage.has(id)) {
      const contacts = matchesFor(sheet, row);
      coverage.set(id, contacts.some((c) => !c.held) ? "known" : contacts.length ? "held" : "missing");
    }
    if (sheet && filters.coverage && coverage.get(id) !== filters.coverage) continue;
    for (const topic of row.topics) {
      if (!base.has(topic)) base.set(topic, new Set());
      base.get(topic).add(id);
    }
    if (!terms.every((term) => has(row, term))) continue;
    if (!all.has(id)) all.set(id, []);
    all.get(id).push(row);
  }
  const known = new Set();
  for (const [id, matches] of all) {
    const seen = new Set(matches.flatMap((r) => r.topics));
    if (coverage.get(id) === "known") known.add(id);
    for (const label of seen) {
      if (!counts.has(label)) counts.set(label, new Set());
      counts.get(label).add(id);
    }
    const evidence = filters.segment ? matches.filter((r) => r.topics.includes(filters.segment)) : matches;
    if (!evidence.length) continue;
    evidence.sort(order);
    const row = evidence[0];
    const segment = filters.segment || row.topics.find((t) =>
      terms.length && terms.every((q) => has({ text: " " + words(t) + " " }, q))) || row.topics[0] || "Other";
    result.push({ id, row, segment, evidence, reason: matchReason(row, terms) });
  }
  const nameOrder = (a, b) => byName(a.row.name, b.row.name) || byName(a.id, b.id);
  result.sort((a, b) => {
    if (filters.order === "name") return nameOrder(a, b);
    const stack = filters.order === "evidence" && a.row.source !== "csv" ? b.evidence.length - a.evidence.length : 0;
    return stack || order(a.row, b.row) || nameOrder(a, b);
  });
  const segments = [...counts].map(([label, ids]) => ({ label, ids, count: ids.size, size: base.get(label).size }))
    .sort((a, b) => b.count - a.count || byName(a.label, b.label));
  return { result, segments, known, total: all.size, records: result.reduce((n, c) => n + c.evidence.length, 0) };
}

export function compareSegments(a, b, known) {
  const left = [], right = [], both = [];
  for (const id of a.ids) (b.ids.has(id) ? both : left).push(id);
  for (const id of b.ids) if (!a.ids.has(id)) right.push(id);
  const group = (name, ids) => ({ name, count: ids.length, known: ids.filter((id) => known.has(id)).length });
  return { total: left.length + right.length + both.length,
    groups: [group(a.label + " only", left), group("Both", both), group(b.label + " only", right)] };
}

export function selection({ row, segment }) {
  const opening = row.source === "cordis" ? "I saw " + row.name + " listed on the " + row.title + " project." : "";
  return { row, segment, opening: safeText(opening) ? opening : "", email: "", name: "", title: "" };
}

export const defaultDraft = {
  name: "", offer: "", audience: "", permission: "", budget: "",
  followups: [],
  subject: "A question for {company}",
  message: "Hi {first_name},\n\n{icp_fact}\n\n{offer}\n\nWould a short example be useful?\n\nIf you’d prefer no more emails, please let me know.",
};

export function preview(template, item, offer) {
  const fields = { first_name: clean(item.name).split(" ")[0] || "there", company: item.row.name,
    offer: offer.trim(), icp_fact: item.opening.trim() };
  return template.trim().replace(/\{(first_name|company|offer|icp_fact)\}/g, (_, key) => fields[key]);
}

export function payload(list, draft, stops, requestId) {
  const used = new Set();
  const accounts = list.map((item) => {
    const { row, segment } = item;
    const email = lower(item.email);
    ensure(!email || supportedEmail(email), "Check the contact email for " + row.name + ".");
    ensure(!email || !stops?.has(email), "Remove the opted-out address for " + row.name + ".");
    ensure(!email || !used.has(email), "One address is assigned to more than one company.");
    ensure(email || !(item.name.trim() || item.title.trim()), "Add an email or clear the contact fields for " + row.name + ".");
    if (email) used.add(email);
    return { name: row.name, key: row.key, source: row.source, segment, opening: optional(item.opening),
      project: row.project, listing: row.source === "hiring" ? row.url : undefined,
      contact: email ? { email, name: optional(item.name), title: optional(item.title) } : null };
  });
  ensure(accounts.length && accounts.length <= 50, "Choose 1 to 50 companies.");
  if (!draft) return accounts;
  const budget = Math.round(Number(draft.budget) * 100);
  ensure(Number.isSafeInteger(budget) && budget > 0 && budget <= 1e9, "Set a positive monthly tracking budget in USD.");
  ensure(!used.size || draft.permission.trim(), "Record the permission source for the contacts.");
  const followups = (draft.followups || []).map(({ wait_days, subject, message }) => ({
    wait_days: Number(wait_days), subject: subject.trim(), message: message.trim(),
  }));
  return { accounts, name: draft.name.trim(), offer: draft.offer.trim(), audience: draft.audience.trim(),
    subject: draft.subject.trim(), message: draft.message.trim(), budget_cents: budget,
    ...(followups.length ? { followups } : {}),
    permission_source: used.size ? optional(draft.permission) : null, request_id: requestId };
}
