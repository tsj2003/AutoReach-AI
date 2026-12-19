import { initialFilter, interpret, search, words } from "./data.js";

const topicKey = (tag) => tag.normalize("NFC").trim().toLowerCase();
const broad = new Set(["software company", "software industry", "startup company", "technology company",
  "software", "business", "company", "industry", "startup", "technology"]);

// Frequency by unique company in the directory. A second project doesn't count as a second business.
export function topicIndex(rows) {
  const labels = new Map(), keys = new Set();
  for (const row of rows) {
    keys.add(row.key);
    for (const topic of row.topics) {
      const key = topicKey(topic);
      if (!key) continue;
      if (!labels.has(key)) labels.set(key, new Set());
      labels.get(key).add(row.key);
    }
  }
  const weights = new Map();
  for (const [key, ids] of labels) {
    const weight = Math.log((1 + keys.size) / (1 + ids.size)) + 1;
    weights.set(key, broad.has(key) ? 0.05 : weight);
  }
  return weights;
}

// Choose one supporting record before ranking. Never stitch facts from several projects together.
export function related(seed, candidates, index) {
  const topics = new Set(seed.topics.map(topicKey));
  const ranked = [];
  for (const company of candidates) {
    if (company.row.source !== seed.source || company.row.key === seed.key ||
        (seed.domain && company.row.domain === seed.domain)) continue;
    let best;
    for (const row of company.evidence) {
      const match = [...new Map(row.topics.map(t => [topicKey(t), t])).entries()]
        .filter(([key]) => topics.has(key) && index.has(key))
        .sort(([a], [b]) => index.get(b) - index.get(a));
      if (!match.length) continue;
      const weight = match.reduce((sum, [key]) => sum + index.get(key), 0);
      if (best && best.weight >= weight) continue;
      const country = row.locations.find(place => seed.locations.includes(place));
      const weak = match.every(([key]) => broad.has(key));
      const visible = match.slice(0, 3).map(([, name]) => name).join(" · ");
      const reason = (weak ? "Broad category only" : seed.source === "cordis" ? "Shared project topics" : "Shared topics")
        + " · " + visible + (country ? " · Same country (" + country + ")" : "");
      const evidence = [row, ...company.evidence.filter(other => row !== other)];
      best = { weight, country, weak, company: { ...company, evidence, row, segment: match[0][1], reason } };
    }
    if (best) ranked.push(best);
  }
  ranked.sort((a, b) => b.weight - a.weight || Number(!!b.country) - Number(!!a.country) ||
    a.company.row.name.localeCompare(b.company.row.name, "en") || a.company.id.localeCompare(b.company.id, "en"));
  const seen = new Set();
  const results = [];
  for (const item of ranked) {
    const domain = item.company.row.domain;
    if (domain && seen.has(domain)) continue;
    if (domain) seen.add(domain);
    results.push(item.company);
  }
  return { results, broadOnly: ranked.length > 0 && ranked.every(c => c.weak) };
}

// Only show searches which reproduce actual hits. Keep exclusions and contact filters intact.
export function profileSearches(profile, rows, now, filters, sheet = null) {
  if (!profile || profile.status !== "ok" || !["llm", "evidence"].includes(profile.source)) return [];
  const clean = (values) => Array.isArray(values) ? values.filter(x =>
    typeof x === "string" && x.trim().length >= 2 && x.length <= 80 && !/[<>{}@]/.test(x)) : [];
  const choices = [...clean(profile.target_industries), ...clean(profile.search_keywords)];
  const seen = new Set(), options = [];
  for (const title of choices.slice(0, 16)) {
    const parsed = interpret(title, []);
    const key = words(parsed.terms);
    if (!key || seen.has(key) || parsed.exclude || parsed.place || parsed.window || parsed.terms.includes(".")) continue;
    seen.add(key);
    const query = { ...initialFilter, ...filters, terms: parsed.terms, segment: "" };
    const count = search(rows, query, now, sheet).result.length;
    if (count) options.push({ label: title.trim(), count, query });
    if (options.length === 5) break;
  }
  return options;
}
