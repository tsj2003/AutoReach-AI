import { initialFilter, roleLabels } from "./data.js";

// Opt-in on this browser. Never include CSV results, coverage, contacts, job text,
// personal notes or the unparsed search prompt in a comparison.
export const searchKey = "attainly.company-searches.v1";
export const savedLimit = 6;
export const roles = ["All roles", "Sales", "Marketing", "Customer success", "Software engineer", "Operations",
  "Data science", "Product manager", "Finance", "Design", "Recruiter"];

export function criteria(source, role, filters) {
  if (!["technology", "cordis", "hiring"].includes(source) || filters.coverage) return null;
  const { terms, place, exclude, segment, small, window, leadership = "" } = filters;
  if (typeof leadership !== "string" || (leadership && (source !== "technology" || !Object.hasOwn(roleLabels, leadership)))) return null;
  if (![terms, place, exclude, segment].every((s) => typeof s === "string" && s.length <= 180)
      || typeof small !== "boolean" || (small && source !== "cordis")
      || !["", "30", "90", "soon"].includes(window) || (window === "soon" && source !== "cordis")
      || (window && source === "technology") || (source === "hiring" && !roles.includes(role))) return null;
  return { source, role: source === "hiring" ? role : roles[0],
    filters: { ...initialFilter, terms, place, exclude, segment, small, window, leadership } };
}

export function label({ source, role, filters: f }) {
  return [{ technology: "Tech", cordis: "EU projects", hiring: "Hiring" }[source],
    source === "hiring" && role, f.terms, f.place, f.small && "SMEs", f.segment, roleLabels[f.leadership],
    f.window === "soon" ? "Starts in 90 days" : f.window && "Last " + f.window + " days",
    f.exclude && "Excluding " + f.exclude].filter(Boolean).join(" · ");
}

// Store published company IDs plus the specific projects seen. For the rolling
// jobs feed keep only a company identifier and the newest update time.
export function snapshot(result) {
  return result.map(({ row, evidence }) => {
    if (row.source === "cordis") return [row.key, ...new Set(evidence.map((r) => r.project))];
    if (row.source === "hiring") return [row.key, String(Math.max(...evidence.map((r) => r.updated)))];
    if (row.source === "technology") return [row.key];
    throw new Error("CSV comparisons stay in this tab.");
  });
}

export function changes(saved, current) {
  const previous = new Map(saved.rows.map(([key, ...ids]) => [key, new Set(ids)]));
  const badges = new Map();
  let added = 0;
  for (const [key, ...ids] of current) {
    const known = previous.get(key);
    if (!known) {
      added++;
      badges.set(key, "New match");
    } else if (saved.source === "cordis" && ids.some((id) => !known.has(id))) {
      badges.set(key, "Additional project");
    } else if (saved.source === "hiring" && Number(ids[0]) > Number([...known][0])) {
      badges.set(key, "Newer listing");
    }
  }
  return { added, updated: badges.size - added, absent: previous.size - current.length + added, badges };
}

export function readSaved(raw) {
  if (raw == null) return [];
  const records = JSON.parse(raw);
  const invalid = () => { throw new Error("These saved searches can’t be read."); };
  if (!Array.isArray(records) || records.length > savedLimit) invalid();
  return records.map(({ source, role, filters, at, asOf, id, rows }) => {
    const query = filters && criteria(source, role, filters);
    if (!query || typeof id !== "string" || !/^[0-9a-f-]{36}$/i.test(id)
        || ![at, asOf].every((n) => Number.isSafeInteger(n) && n > 0 && n < 4_102_444_800_000)
        || !Array.isArray(rows) || rows.length > 10000
        || rows.some((row) => !Array.isArray(row) || !row.length || row.some((v) =>
          typeof v !== "string" || !/^[\w-]{1,180}$/.test(v)))) invalid();
    return { ...query, at, asOf, id, rows };
  });
}
