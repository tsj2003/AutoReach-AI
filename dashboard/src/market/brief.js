import { interpret, splitExclusions, words } from "./data.js";
import { roles } from "./watch.js";

export function roleFor(terms) {
  return roles.slice(1).find(r => (" " + terms + " ").includes(" " + words(r) + " "));
}

export function wantsJobs(raw) {
  return /(?:^|[\s,;])hiring(?=[\s,;:]|$)/i.test(splitExclusions(raw)[0]);
}

// An employer's country and a job's location are different claims. Keep both
// sides of the brief inspectable and never infer a join from a name match.
export function hiringBrief(raw, source, locations) {
  if (source === "csv" || !wantsJobs(raw)) return null;
  const split = raw.trim().match(/^(.+?)\s+hiring(?:[\s,:]+|$)(.*)$/i);
  if (!split) return null;
  const [, profile, opening] = split;
  const company = interpret(profile, source === "hiring" ? [] : locations);
  if (!company.terms && !company.place && !company.window && !company.small && !company.min) return null;
  const job = interpret(opening, []);
  const firstHire = /(?:^| )first(?: |$)/.test(job.terms);
  const plural = { engineers: "engineer", managers: "manager", recruiters: "recruiter" };
  job.terms = job.terms.split(" ").filter(s => !["their", "its", "our", "first", "remote", "roles", "role"].includes(s))
    .map(s => Object.hasOwn(plural, s) ? plural[s] : s).join(" ");
  company.exclude = job.exclude;
  let directory = source === "cordis" || company.small || company.window === "soon" ? "cordis" : "technology";
  if (company.min || company.max) directory = "csv";
  const unsupported = job.min || job.max || job.small || job.window === "soon" ||
    (directory === "technology" && company.window) || (directory === "csv" && (company.small || company.window === "soon"));
  return { raw, source: directory, company, job, firstHire, role: roleFor(job.terms) || roles[0],
    problem: unsupported ? "Use company size or project dates before “hiring”. Place job dates after it. Headcount and SME status need different sources." : "" };
}

export function hiringOptions({ job, role, company }) {
  const choices = [{ filters: job, title: "Role keywords" }];
  const terms = role === roles[0] ? job.terms : words(role);
  const place = job.place || company.place;
  const relaxed = terms !== job.terms;
  if (relaxed || place !== job.place) {
    choices.push({ filters: { ...job, terms, place },
      title: relaxed ? "Broader role" : "Try the company country as job location" });
  }
  return choices;
}
