import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { changes, criteria, label, readSaved, snapshot } from "../src/market/watch.js";
import { hiringBrief, hiringOptions } from "../src/market/brief.js";
import {
  compareSegments, day, defaultDraft, initialFilter, interpret, jobs, matchesFor, payload,
  preview, projects, readSheet, search, selection, technology,
} from "../src/market/data.js";

const at = Date.parse("2026-12-19T00:00:00Z");
const companies = projects({ format: 1, links: [["c1", "p1", true, "participant"], ["c1", "p2", true, "participant"],
  ["c2", "p2", false, "participant"], ["c3", "p3", true, "coordinator"]],
companies: { c1: ["First", "ES", "first.test"], c2: ["Second", "ES", "second.test"], c3: ["Third", "DE", ""] },
projects: {
  p1: ["P1", "2026-11-01", "2026-12-23", "2028-01-01", ["machine learning", "artificial intelligence"]],
  p2: ["P2", "2026-09-01", "2026-10-01", "2027-06-30", ["artificial intelligence", "software"]],
  p3: ["P3", "2026-12-05", "2027-02-01", "2027-10-01", ["machine learning"]],
} });
const scan = (patch, rows = companies, sheet = null) => search(rows, { ...initialFilter, ...patch }, at, sheet);

test("the published indexes contain source records, not mock contacts", () => {
  for (const [name, build] of [["technology", technology], ["cordis", projects]]) {
    const data = JSON.parse(readFileSync(new URL("../public/market/" + name + ".json", import.meta.url)));
    const rows = build(data);
    assert.equal(new Set(rows.map((r) => r.key)).size, Object.keys(data.companies).length);
    assert.ok(rows.every((r) => r.url.startsWith("https://") && r.topics.length && !r.email));
    assert.ok(rows.every((r) => /^(https:\/\/www\.wikidata\.org\/wiki\/Q\d+|https:\/\/cordis\.europa\.eu\/project\/id\/\d+)$/.test(r.url)));
    if (name === "cordis") assert.ok(rows.every((r) => r.start < r.end && r.date <= data.archiveDate));
  }
});

test("a plain-language brief stays inspectable including limitations", () => {
  assert.deepEqual(interpret("Find AI companies in Spain excluding banking", []),
    { ...initialFilter, terms: "ai", place: "Spain", exclude: "banking" });
  assert.deepEqual(interpret("SaaS in the US", []),
    { ...initialFilter, terms: "saas", place: "United States" });
  assert.equal(interpret("Upcoming projects in Germany", []).window, "soon");
  assert.equal(interpret("SMEs in Spain", []).small, true);
  assert.equal(interpret("Sales in the UK", []).place, "United Kingdom");
  assert.equal(interpret("Sales in the U.K.", []).place, "United Kingdom");
  assert.equal(interpret("Software in the U.S.A.", []).place, "United States");
  assert.equal(interpret("Find https://www.excluding.ai/", []).terms, "excluding.ai");
  assert.equal(interpret("first sales leader", []).terms, "first sales leader");
  assert.equal(interpret("software in India with 10–50 employees", []).max, "50");
  assert.equal(interpret("Healthcare in Côte d’Ivoire", ["Côte d’Ivoire"]).place, "Côte d’Ivoire");
});

test("industry queries require topic evidence and domains remain directly searchable", () => {
  const rows = technology({ format: 1, companies: {
    Q1: ["Studio", "studio.ai", ["DE"], ["design"], ["software company"]],
    Q2: ["Market AI", "market.example", ["DE"], ["retail"], ["software company"]],
    Q3: ["Research", "research.example", ["DE"], ["generative artificial intelligence"], ["startup company"]],
    Q4: ["Network", "network.us", ["IN"], ["SaaS"], ["technology company"]],
    Q5: ["Systems", "systems.test", ["DE"], ["artificial", "intelligence"], ["company"]],
  } });
  const find = (query) => scan(interpret(query, []), rows).result;
  for (const query of ["AI companies in Germany", "artificial intelligence in Germany"]) {
    assert.deepEqual(find(query).map((c) => c.row.key), ["Q3"]);
    assert.match(find(query)[0].reason, /generative artificial intelligence/i);
  }
  assert.deepEqual(find("https://www.studio.ai").map((c) => c.row.key), ["Q1"]);
  assert.equal(find("Find studio.ai.")[0].reason, "Exact domain · studio.ai");
  assert.deepEqual(find("network.us").map((c) => c.row.key), ["Q4"]);
  assert.equal(find("studio.ai in the US").length, 0);
  assert.equal(find("Software in Germany excluding studio.ai").length, 1);
  assert.equal(find("software as a service in India")[0].row.key, "Q4");
  assert.equal(find("studio").length, 1);
});

test("the AI shortcut requires a related source topic for every result in both published indexes", () => {
  for (const [name, build] of [["technology", technology], ["cordis", projects]]) {
    const rows = build(JSON.parse(readFileSync(new URL("../public/market/" + name + ".json", import.meta.url))));
    for (const brief of ["AI companies in Germany", "AI"]) {
      const { result } = scan(interpret(brief, []), rows);
      assert.ok(result.length > 0);
      assert.ok(result.every((c) => c.evidence.every((r) =>
        r.topics.some((t) => /\b(ai|artificial intelligence)\b/i.test(t)))));
    }
  }
});

test("company and hiring evidence stay independent with explicit, limited alternatives", () => {
  const briefing = hiringBrief("B2B SaaS in the US hiring their first sales leader", "technology", []);
  assert.deepEqual(briefing.company, { ...initialFilter, terms: "b2b saas", place: "United States" });
  assert.deepEqual(briefing.job, { ...initialFilter, terms: "sales leader" });
  assert.equal(briefing.role, "Sales");
  assert.equal(briefing.firstHire, true);
  const options = hiringOptions(briefing);
  assert.deepEqual(options.map(({ filters }) => [filters.terms, filters.place]),
    [["sales leader", ""], ["sales", "United States"]]);
  const other = hiringBrief("AI companies in Germany hiring software engineers in France excluding banks", "technology", []);
  assert.equal(other.role, "Software engineer");
  assert.equal(other.job.place, "France");
  assert.equal(other.company.place, "Germany");
  assert.equal(other.company.exclude, "banks");
  assert.equal(other.job.exclude, "banks");
  assert.equal(other.firstHire, false);
  assert.equal(hiringOptions(other).length, 1);
  assert.equal(hiringBrief("hiring.ai", "technology", []), null);
  assert.equal(hiringBrief("hiring sales in the US", "technology", []), null);
  assert.equal(hiringBrief("Fintech except hiring agencies", "technology", []), null);
  assert.equal(hiringBrief("Fintech hiring sales", "csv", []), null);
});

test("split research preserves dates, SMEs, domain exclusions and size requirements", () => {
  const eu = hiringBrief("Renewable energy SMEs in Spain hiring sales in the past 30 days without studio.ai", "cordis", []);
  assert.equal(eu.source, "cordis");
  assert.equal(eu.company.small, true);
  assert.equal(eu.company.terms, "renewable energy");
  assert.equal(eu.company.exclude, "studio.ai");
  assert.equal(eu.job.window, "30");
  assert.equal(eu.job.place, "");
  assert.equal(eu.job.exclude, "studio.ai");
  const large = hiringBrief("Fintech with 50–200 employees hiring data scientists", "technology", []);
  assert.equal(large.source, "csv");
  assert.equal(large.company.min, "50");
  assert.equal(large.company.max, "200");
  assert.equal(large.company.terms, "fintech");
  assert.equal(large.job.terms, "data scientists");
  assert.equal(large.role, "All roles");
  const sales = hiringBrief("studio.ai hiring sales", "hiring", []);
  assert.equal(sales.company.terms, "studio.ai");
  assert.equal(sales.source, "technology");
  assert.equal(hiringOptions(sales).length, 1);
});

test("compare the union instead of summing overlapping companies", () => {
  const { result, segments, total, records } = scan({});
  assert.equal(total, 3); assert.equal(records, 4);
  assert.equal(result[0].evidence.length, 2);
  const compare = compareSegments(segments.find((s) => s.label === "artificial intelligence"),
    segments.find((s) => s.label === "machine learning"), new Set(["cordis:c1"]));
  assert.equal(compare.total, 3);
  assert.deepEqual(compare.groups.map((g) => [g.count, g.known]), [[1, 0], [1, 1], [1, 0]]);
});

test("future starts and recent signatures are separate, expired records and unknown facts are omitted", () => {
  assert.equal(scan({ window: "soon" }).total, 2);
  assert.equal(scan({ window: "30" }).total, 1);
  assert.equal(scan({ window: "90", small: true, place: "Spain" }).total, 1);
  assert.equal(scan({ min: 1 }).total, 0);
  assert.equal(scan({ terms: "ai", small: true }).total, 1);
  assert.equal(scan({ terms: "AI", exclude: "machine learning" }).total, 1);
  assert.equal(scan({ terms: "AI", segment: "software" }).result[0].row.project, "p2");
  assert.equal(search(companies, initialFilter, Date.parse("2030-01-01")).total, 0);
  const narrowed = scan({ terms: "ML", segment: "artificial intelligence" });
  assert.equal(narrowed.total, 2);
  assert.equal(narrowed.result.length, 1);
  assert.equal(scan({ terms: "ML" }).segments.find((s) => s.label === "artificial intelligence").size, 2);
});

test("browser removes expired listings, deduplicates pages and never infers the employer's location", () => {
  const ad = { name: "Lab", key: "lab", url: "job", updated: at / 1000 - 10, expires: at / 1000 + 1,
    locations: [], title: "Product", topics: ["Product-Design"] };
  const rows = jobs([ad, ad]);
  assert.equal(scan({}, rows).records, 1);
  assert.equal(scan({ place: "India" }, rows).total, 0);
  assert.equal(search(rows, initialFilter, at + 1000).total, 0);
  assert.equal(day(at), "2026-12-19");
});

test("CSV handles quoted text, domain joins, repeated contacts and opt-outs in another company", () => {
  const csv = readSheet('\ufeffCompany,domain,email,is unsubscribed,industry,employees,Country,signal\n' +
    '"First, Inc",https://www.first.test,operator@example.test,no,AI,41,IN,"New\nproject"\n' +
    'First,first.test,person@example.test,no,Software,42,India,\n' +
    'First,first.test,person@example.test,no,Software,42,India,\n' +
    'Different,other.test,OPERATOR@example.test,yes,Software,,,');
  assert.equal(csv.companies, 2);
  assert.equal(csv.stops.size, 1);
  assert.equal(csv.rows[0].title, "New project");
  assert.deepEqual(matchesFor(csv, companies[0]).map((c) => c.held), [true, false]);
  assert.equal(scan({ coverage: "known" }, companies, csv).total, 1);
  assert.equal(scan({ coverage: "missing" }, companies, csv).total, 2);
  assert.equal(scan({ coverage: "held" }, csv.rows, csv).total, 1);
  assert.equal(scan({ place: "India", min: 10, max: 50 }, csv.rows, csv).total, 1);
  assert.equal(scan({ exclude: "ai" }, csv.rows, csv).total, 1);
});

test("no contact suggestion across conflicting domains or ambiguous names", () => {
  const csv = readSheet("company,domain,email\nFirst,wrong.test,one@example.test\nThird,a.test,two@example.test\nThird,b.test,three@example.test");
  assert.deepEqual(matchesFor(csv, companies[0]), []);
  assert.deepEqual(matchesFor(csv, companies[3]), []);
});

test("malformed or ambiguous local files cannot silently ignore stops", () => {
  for (const s of ["company,email,unsubscribed\nAcme,user@example.test,", "company,unsubscribed\nAcme,yes",
    "company,email,status\nAcme,u@example.test,opted_out", 'company\n"broken', "company,signal_date\nAcme,2026-02-30",
    "company,industry,segment\nAcme,Sales,Services", "company,domain\nAcme,a@b.co", "email\na@example.test"]) {
    assert.throws(() => readSheet(s));
  }
});

test("only an explicit, unique, non-blocked contact with permission crosses into a paused campaign", () => {
  const [first, second] = scan({}).result.map(selection);
  const draft = { ...defaultDraft, name: "Pilot", audience: "AI", offer: "Plans", budget: "9.99" };
  assert.equal(payload([first], draft, null, "key").accounts[0].contact, null);
  first.email = "Owner@example.test";
  assert.throws(() => payload([first], draft, null, "key"), /permission/);
  draft.permission = "Workshop";
  assert.throws(() => payload([first], draft, new Set(["owner@example.test"]), "key"), /opted-out/);
  second.email = "owner@example.test";
  assert.throws(() => payload([first, second], draft, null, "key"), /more than one/);
  assert.equal(payload([first], draft, null, "key").budget_cents, 999);
  first.name = "Jesse Smith";
  assert.equal(preview("{first_name} at {company} · {offer}", first, "Plans"), "Jesse at First · Plans");
  assert.match(preview("{icp_fact}", first, "Plans"), /P1/);
});

test("a recheck distinguishes new companies, additional projects and disappearing results", () => {
  const previous = { source: "cordis", rows: snapshot(scan({ window: "soon" }).result) };
  const current = snapshot(scan({ place: "Spain" }).result);
  const diff = changes(previous, current);
  assert.deepEqual([diff.added, diff.updated, diff.absent], [1, 1, 1]);
  assert.equal(diff.badges.get("c1"), "Additional project");
  assert.equal(diff.badges.get("c2"), "New match");
  assert.equal(changes({ source: "cordis", rows: current }, current).badges.size, 0);
  assert.deepEqual(previous.rows, [["c1", "p1"], ["c3", "p3"]]);
});

test("saved hiring checks only retain company identifiers and time, never job text or contacts", () => {
  const record = (time) => ({ row: { source: "hiring", key: "company", email: "lab@example.test" },
    evidence: [{ title: "Job title", updated: time }, { updated: 3 }] });
  assert.deepEqual(snapshot([record(6)]), [["company", "6"]]);
  const previous = { source: "hiring", rows: snapshot([record(5)]) };
  assert.equal(changes(previous, snapshot([record(6)])).updated, 1);
  assert.equal(changes(previous, snapshot([record(1)])).updated, 0);
  assert.equal(changes(previous, []).absent, 1);
});

test("only explicit public filters round-trip, with no CSV material or contact filter", () => {
  const query = criteria("cordis", "Sales", { ...initialFilter, window: "soon", extras: "avoid" });
  assert.equal(label(query), "EU projects · Starts in 90 days");
  const record = { ...query, id: crypto.randomUUID(), at, asOf: at, rows: snapshot(scan({}).result) };
  assert.deepEqual(readSaved(JSON.stringify([record])), [record]);
  assert.equal(criteria("technology", "Sales", { ...initialFilter, coverage: "known" }), null);
  assert.equal(criteria("csv", "", initialFilter), null);
  assert.equal(criteria("hiring", "Other", initialFilter), null);
  assert.throws(() => snapshot(scan({}, readSheet("company,email\nShop,a@example.test").rows).result), /CSV/);
  assert.throws(() => readSaved(JSON.stringify([{ ...record, source: "invalid" }])));
  assert.throws(() => readSaved(JSON.stringify([{ ...record, rows: [["unexpected value"]] }])));
  assert.throws(() => readSaved("{"));
});


import { related, profileSearches, topicIndex } from "../src/market/recommend.js";
import { openingFor, sequenceReview, followupOptions } from "../src/market/sequence.js";

test("similarity ranks uncommon exact evidence first, respects constraints, dedupes websites and keeps explanations", () => {
  const rows = technology({ format: 1, companies: {
    Q1: ["Example", "seed.test", ["ES"], ["Payments", "software"], ["software company"]],
    Q2: ["Alias", "seed.test", ["ES"], ["Payments"], []],
    Q3: ["Library", "library.test", ["ES"], ["software"], ["software company"]],
    Q4: ["Rare", "rare.test", ["DE"], ["Payments"], []],
    Q5: ["Nearby", "near.test", ["ES"], ["payments"], []],
    Q6: ["Twin", "near.test", ["ES"], ["payments"], []],
    Q7: ["Only a word", "diff.test", ["ES"], ["Mobile payments"], []],
    Q8: ["Blocked", "b.test", ["ES"], ["Payments"], []],
  } });
  const frequencies = topicIndex(rows);
  const calculate = filter => related(rows[0], scan({ exclude: "blocked", ...filter }, rows).result, frequencies);
  assert.deepEqual(calculate({}).results.map(o => o.row.key), ["Q5", "Q4", "Q3"]);
  assert.deepEqual(calculate({ place: "Spain" }).results.map(o => o.row.key), ["Q5", "Q3"]);
  assert.match(calculate({}).results[0].reason, /payments.*Spain/);
  assert.equal(calculate({ terms: "library" }).broadOnly, true);
  const multi = related(companies[2], scan({}).result, topicIndex(companies)).results;
  assert.equal(multi[0].row.title, "P2");
  assert.equal(multi[0].row, multi[0].evidence[0]);
  assert.equal(multi[0].evidence.length, 2);
});

test("real index comparisons cite only overlapping source topics on the visible row", () => {
  for (const [name, build] of [["technology", technology], ["cordis", projects]]) {
    const rows = build(JSON.parse(readFileSync(new URL("../public/market/" + name + ".json", import.meta.url))));
    const { result } = scan(interpret("AI", []), rows);
    const { results } = related(result[0].row, result, topicIndex(rows));
    assert.ok(results.length > 0);
    for (const item of results) {
      assert.ok(item.row.topics.includes(item.segment));
      assert.ok(result[0].row.topics.some(t => t.toLowerCase() === item.segment.toLowerCase()));
      assert.notEqual(item.row.key, result[0].row.key);
    }
  }
});

test("business suggestions reproduce nonzero matches without erasing exclusions or relying on a low evidence guess", () => {
  const profile = { status: "ok", source: "evidence", target_industries: ["AI", "Artificial intelligence"],
    search_keywords: ["Empty", "software", "ML", "Fintech in the US"] };
  const check = (data) => profileSearches(data, companies, at, { ...initialFilter, exclude: "second" });
  assert.deepEqual(check(profile).map(o => [o.label, o.count]), [["AI", 1], ["software", 1], ["ML", 2]]);
  assert.deepEqual(check({ ...profile, status: "low_evidence" }), []);
  assert.deepEqual(check({ ...profile, source: "fallback" }), []);
  for (const option of check(profile)) assert.equal(scan(option.query).result.length, option.count);
});

test("reviewed steps check every merged draft, show cumulative dates and never upgrade an expired signal", () => {
  const item = selection(scan({}).result[0]);
  const draft = { ...defaultDraft, offer: "A short example.", followups: followupOptions };
  const report = sequenceReview(draft, [item], at);
  assert.deepEqual(report.schedule, [0, 3, 8]);
  assert.deepEqual(report.errors, []);
  const bad = step => sequenceReview({ ...draft, followups: [{ ...followupOptions[0], ...step }] }, [item], at).errors;
  for (const patch of [{ wait_days: 0 }, { wait_days: 2.3 }, { subject: "{fake}" }, { message: "" }]) {
    assert.ok(bad(patch).length);
  }
  const expired = { ...item, row: { ...item.row, source: "hiring", expires: at / 1000 } };
  assert.equal(openingFor(expired, at), "");
  assert.match(sequenceReview(draft, [expired], at).issues.join(" "), /expired/);
  assert.equal(preview("{first_name}", { ...item, name: "Ana Hart" }, ""), "Ana");
});


test("listed roles use referenced statements, filter by role and leave the campaign contact empty", async () => {
  const { technologyFilters } = await import("../src/market/data.js");
  const data = JSON.parse(readFileSync(new URL("../public/market/technology.json", import.meta.url)));
  const rows = technology(data);
  const listing = technologyFilters(interpret("SaaS CEOs", []));
  assert.equal(listing.leadership, "P169");
  assert.equal(listing.terms, "saas");
  assert.throws(() => technologyFilters(interpret("founders and CEOs", [])), /one listed role/);
  const firms = search(rows, listing, at).result;
  assert.ok(firms.length);
  for (const firm of firms) {
    const key = firm.row.key;
    assert.ok(data.leadership.claims[key].some(([prop])=>prop==="P169"));
    assert.equal(payload([selection(firm)], null)[0].contact, null);
    assert.ok(firm.row.leaders.every(p => /^Q\d+$/.test(p.id) && !p.name.includes("@") && !p.email));
    assert.ok(!JSON.stringify(payload([selection(firm)], null)).includes('"leaders"'));
  }
  const saved = criteria("technology", "", listing);
  assert.equal(saved.filters.leadership, "P169");
  assert.equal(criteria("cordis", "", listing), null);
  assert.equal(criteria("technology", "", {...listing,leadership:"CEO"}), null);
  assert.equal(criteria("technology", "", {...listing,leadership:undefined}).filters.leadership, "");
  assert.equal(scan({leadership: "any"}, rows).total, Object.keys(data.leadership.claims).length);
});

test("a public role hint requires exact company domain and name and cannot reactivate a stop", () => {
  const [row] = technology({format:1,companies:{Q1:["Workshop","workshop.test",["US"],["Finance"],[]]},
    leadership:{asOf:"2026-12-19",claims:{Q1:[["P169","Q2","Director Example"],["P112","Q2","Director Example"]]}}});
  const list = (domain, name, stop) => readSheet(
    "company,domain,email,full_name,unsubscribed\nWorkshop," + domain + ",guest@example.test," + name + "," + stop);
  const suggestions = matchesFor(list("workshop.test","Director Example","no"), row);
  assert.equal(suggestions[0].listed,"CEO, Founder");
  assert.equal(matchesFor(list("workshop.test","director example","yes"), row)[0].listed, undefined);
  assert.equal(matchesFor(list("","Director Example","no"), row)[0].listed, undefined);
  assert.equal(matchesFor(list("workshop.test","Director","no"), row)[0].listed, undefined);
  assert.deepEqual(matchesFor(list("another.test","Director Example","no"), row), []);
});
