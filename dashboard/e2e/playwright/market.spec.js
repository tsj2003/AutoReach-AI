import { test, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

test.beforeEach(async ({ page, baseURL }) => {
  const target = new URL(baseURL);
  if (!["127.0.0.1", "localhost"].includes(target.hostname)) throw new Error("Use an isolated local app.");
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    return url.origin === target.origin || url.protocol === "data:" ? route.continue() : route.abort();
  });
});

const button = (page, name) => page.getByRole("button", { name, exact: true });
const csv = (data) => ({ name: "prospects.csv", mimeType: "text/csv", buffer: Buffer.from(data) });
const rows = (n) => "company,domain,industry,country,employees,signal,signal_date,email,full_name,title,unsubscribed\n" +
  Array.from({ length: n }, (_, i) =>
    "Lab " + i + ",lab" + i + ".test,Software,India,25,Workshop,2026-11-30,p" + i + "@example.test,Person " + i + ",Founder," + (i ? "no" : "yes")
  ).join("\n");

async function widths(page) {
  for (const width of [320, 375, 768, 844, 1024, 1440]) {
    await page.setViewportSize({ width, height: width === 844 ? 390 : 920 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
}

test("company discovery works anonymously, filters by real projects and opens adjacent segments", async ({ page }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/app/landing");
  await page.getByRole("link", { name: "Find companies" }).last().click();
  const results = page.locator(".mk-company");
  await expect(results.first()).toBeVisible();
  await widths(page);
  await button(page, "AI companies in Germany").click();
  await expect(results.first().locator(".mk-reason")).toContainText(/Matched topic .*?\b(ai|artificial intelligence)\b/i);
  await expect(page.locator(".mk-results")).toHaveAttribute("aria-busy", "false");
  for (const card of await results.all()) {
    await expect(card.locator(".mk-meta")).toContainText("Germany");
    await expect(card.locator(".mk-reason")).toContainText(/\b(ai|artificial intelligence)\b/i);
  }
  await button(page, "Clear filters").click();
  await page.getByLabel("Describe the companies").fill("hiring.ai");
  await button(page, "Search").click();
  await expect(button(page, "Tech")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Keywords", { exact: true })).toHaveValue("hiring.ai");
  await button(page, "Clear filters").click();
  await button(page, "SaaS in the US").click();
  await expect(page.getByRole("combobox", { name: "Country" })).toHaveValue("United States");
  await expect(results.first()).toContainText("United States");
  await expect(results.first().getByRole("link", { name: "Wikidata" })).toHaveAttribute("href", /^https:\/\/www\.wikidata\.org\/wiki\/Q\d+$/);
  await results.first().getByRole("button", { name: /^Shortlist / }).click();
  await button(page, "EU projects").click();
  await button(page, "AI companies in Germany").click();
  await expect(page.getByRole("combobox", { name: "Country" })).toHaveValue("Germany");
  await expect(results.first()).toContainText("Germany");
  await page.getByText("Compare two segments", { exact: true }).click();
  await expect(page.locator(".mk-overlap span")).toHaveCount(3);
  await expect(page.locator(".mk-pair")).toHaveCount(3);
  await page.getByText("Compare two segments", { exact: true }).click();
  await expect(results.first().getByRole("link", { name: "CORDIS project" }).first()).toHaveAttribute("href", /^https:\/\/cordis\.europa\.eu\/project\/id\/\d+$/);
  await page.locator('.mk-bars button[title="machine learning"]').click();
  await expect(page.locator(".mk-neighbors")).toBeVisible();
  const expand = page.locator(".mk-neighbors button");
  const expected = (await expand.textContent()).slice(8);
  await expand.click();
  await expect(page.locator(".mk-list h2")).toHaveText(expected + " companies");
  await expect(page.getByRole("combobox", { name: "Country" })).toHaveValue("Germany");
  await expect(page.getByLabel("Keywords", { exact: true })).toHaveValue("");
  await page.getByLabel("Keywords", { exact: true }).fill("noneinthisindex");
  await expect(page.getByText("No companies match these filters.")).toBeVisible();
  await page.getByRole("button", { name: /Review shortlist/ }).click();
  await expect(page.getByText("1 company selected")).toBeVisible();
  expect(errors).toEqual([]);
});

test("a mixed brief separates employer from job location and never sends the original search", async ({ page }) => {
  const requests = [];
  const now = Math.floor(Date.now() / 1000);
  const job = (key, title, country) => ({ name: "Example " + key, key, title, topics: [], locations: [country],
    url: "https://himalayas.app/companies/" + key + "/jobs/sales", updated: now - 300, expires: now + 3600 });
  await page.route("**/api/market/hiring?*", route => {
    requests.push(new URL(route.request().url()).search);
    return route.fulfill({ json: { stale: false, more: false, checked: now, items: [
      job("one", "Sales leader", "France"), job("two", "Sales associate", "United States"),
      job("three", "Sales representative", "United States"),
    ] } });
  });
  await page.goto("/app/companies");
  await page.locator(".mk-company").first().waitFor();
  const query = "B2B SaaS in the US hiring their first sales leader";
  await page.getByLabel("Describe the companies").fill(query);
  await button(page, "Search").click();
  const company = page.getByRole("region", { name: "Company criteria" });
  const hiring = page.getByRole("region", { name: "Hiring criteria" });
  await expect(page.locator(".mk-brief")).toContainText("cannot confirm a first hire");
  await expect(company).toContainText("B2B SaaS");
  await expect(company).toContainText("United States");
  await expect(hiring).toContainText("Any role location");
  await expect(hiring).toContainText("Role in United States");
  await expect(hiring.getByRole("button")).toHaveText(["View 1 company", "View 2 companies"]);
  await expect(page.locator(".mk-results, .mk-saved")).toHaveCount(0);
  expect(await page.locator(".market").evaluate(root => {
    const it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = it.nextNode())) if (n.data === "0" && n.parentElement.tagName === "SECTION") return true;
    return false;
  })).toBe(false);
  await widths(page);
  await hiring.getByRole("button").first().click();
  await expect(page.locator(".mk-list h2")).toHaveText("1 company");
  await expect(page.locator(".mk-company")).toContainText("France");
  await button(page, "Back to both checks").click();
  await hiring.getByRole("button").last().click();
  await expect(page.locator(".mk-list h2")).toHaveText("2 companies");
  await expect(page.getByLabel("Keywords", { exact: true })).toHaveValue("sales");
  await expect(page.getByLabel("Role location")).toHaveValue("United States");
  await page.locator(".mk-company").first().getByRole("button").click();
  await button(page, "Back to both checks").click();
  const count = (await company.getByRole("button").innerText()).replace(/\D/g, "");
  await company.getByRole("button").click();
  await expect(page.locator(".mk-list h2")).toHaveText(new RegExp("^" + count + " compan"));
  await expect(page.getByRole("combobox", { name: "Country", exact: true })).toHaveValue("United States");
  await expect(page.getByLabel("Keywords", { exact: true })).toHaveValue("b2b saas");
  await expect(page.getByRole("button", { name: /Review shortlist/ })).toBeVisible();
  expect(requests.length).toBeGreaterThan(0);
  expect(requests.every(q => q === "?role=Sales&page=1")).toBe(true);
  expect(await page.evaluate(() => localStorage.getItem("attainly.company-searches.v1"))).toBeNull();
});

test("a hiring outage leaves the directory and numeric file check available", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/app/companies");
  const query = page.getByLabel("Describe the companies");
  await button(page, "SaaS in the US hiring sales").click();
  await expect(page.getByRole("alert")).toContainText("Hiring data is temporarily unavailable");
  const company = page.getByRole("region", { name: "Company criteria" });
  await company.getByRole("button").click();
  await expect(page.locator(".mk-company").first()).toContainText("United States");
  await query.fill("Software in India with 10–50 employees hiring sales");
  await button(page, "Search").click();
  await button(page, "Use my CSV").click();
  await page.getByLabel("Company CSV").setInputFiles(csv(
    "company,country,employees,industry\nSmall,IN,10,Software\nLarge,IN,51,Software\nOther,US,20,Software\n"));
  await expect(page.locator(".mk-list h2")).toHaveText("1 company");
  await expect(page.locator(".mk-company h3")).toHaveText("Small");
  await expect(page.getByLabel("Min. employees")).toHaveValue("10");
  await expect(page.getByLabel("Max. employees")).toHaveValue("50");
  await button(page, "Back to both checks").click();
  await expect(company.getByRole("button")).toHaveText("View 1 company");
  await button(page, "Clear brief").click();
  await expect(page.locator(".mk-brief")).toHaveCount(0);
  await button(page, "Tech").click();
  await query.fill("Fintech except hiring agencies");
  await button(page, "Search").click();
  await expect(button(page, "Tech")).toHaveAttribute("aria-pressed", "true");
});

test("1,000 local CSV rows to one reviewed paused campaign, segment outcomes and contact linkage", async ({ page }) => {
  const writes = [], errors = [], paths = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    const url = new URL(req.url());
    paths.push(url.pathname);
    if (url.pathname.startsWith("/api/market/") && req.method() === "POST") writes.push(req.postDataJSON());
  });
  await page.goto("/app/companies");
  await button(page, "My CSV").click();
  const upload = page.getByLabel("Company CSV");
  await upload.setInputFiles(csv("company,email,unsubscribed\nWorkshop,sample@example.test,unknown\n"));
  await expect(page.getByRole("alert")).toContainText("Use yes or no");
  await upload.setInputFiles(csv(rows(1000)));
  await expect(page.locator(".mk-list h2")).toHaveText("1,000 companies");
  await page.getByLabel("Describe the companies").fill("Software firms in India with 10–50 employees");
  await button(page, "Search").click();
  await expect(page.getByLabel("Min. employees")).toHaveValue("10");
  await expect(page.locator(".mk-list h2")).toHaveText("1,000 companies");
  await button(page, "Shortlist Lab 0").click();
  await button(page, "Shortlist Lab 1").click();
  await page.getByRole("button", { name: /Review shortlist/ }).click();
  await expect(page.getByText("Opted out", { exact: true })).toBeVisible();
  await expect(button(page, "Use contact")).toHaveCount(1);
  await button(page, "Use contact").click();
  await page.getByLabel("Opening line").last().fill("You asked for a workshop plan.");
  await widths(page);
  const download = page.waitForEvent("download");
  await button(page, "Download companies").click();
  const contents = await readFile(await (await download).path(), "utf8");
  expect(contents).toContain('"Lab 0"');
  expect(contents).not.toContain("example.test");
  await button(page, "Prepare campaign").click();
  await page.getByLabel("Campaign name").fill("First market test");
  await page.getByLabel("What can you offer?").fill("We can share two workshop plans.");
  await page.getByLabel("Monthly tracking budget").fill("27.40");
  await page.getByLabel("Permission source").fill("Workshop newsletter requests");
  await page.getByLabel("Preview company").selectOption("1");
  await expect(page.locator(".mk-letter")).toContainText("Hi Person,");
  await expect(page.locator(".mk-letter")).toContainText("You asked for a workshop plan.");
  expect(paths.filter((p) => p.startsWith("/api/"))).toEqual([]);
  await widths(page);
  await page.getByRole("link", { name: "Create workspace" }).click();
  await page.getByLabel("Company name").fill("Local test");
  await page.getByLabel("Work email").fill("market-" + randomUUID() + "@example.test");
  await page.getByLabel("Password", { exact: true }).fill(randomUUID());
  await button(page, "Start 7-day Pro trial").click();
  await expect(page.getByLabel("Campaign name")).toHaveValue("First market test");
  await button(page, "Save paused campaign").click();
  await expect(page.getByRole("heading", { name: "First market test" })).toBeVisible();
  await expect(page.locator(".campaign-detail .page-head")).toContainText("Paused");
  expect(writes).toHaveLength(1);
  expect(writes[0].accounts).toHaveLength(2);
  expect(writes[0].accounts[0].contact).toBeNull();
  expect(writes[0].accounts[1].contact.email).toBe("p1@example.test");
  expect(writes[0].budget_cents).toBe(2740);
  await page.reload();
  const report = page.getByRole("region", { name: "Segment results" });
  await expect(report.locator("tbody tr td")).toHaveText(["2", "1", "0", "0", "0", "0", "0"]);
  await page.getByText("Company shortlist (2)").click();
  await button(page, "Link a contact").first().click();
  await page.getByLabel("Contact email").fill("later@example.test");
  await page.getByLabel("Permission source").fill("Workshop request");
  await button(page, "Add contact").click();
  await expect(report.locator("tbody tr td")).toHaveText(["2", "2", "0", "0", "0", "0", "0"]);
  await widths(page);
  await page.getByRole("link", { name: "Contacts (2)" }).click();
  await expect(page.getByRole("columnheader", { name: "Permission source" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "Workshop newsletter requests" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "Workshop request" })).toBeVisible();
  expect(paths.some((p) => /\/tick$|\/activate$|\/approve-job|\/discover-people|\/enrichment|\/send/.test(p))).toBe(false);
  expect(errors).toEqual([]);
});

test("failed listings leave research intact and a mobile user can switch sources", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/app/companies");
  await page.locator(".mk-company").first().getByRole("button", { name: /^Shortlist / }).click();
  await button(page, "Hiring").click();
  await expect(page.getByRole("alert")).toContainText("Hiring data is temporarily unavailable");
  await button(page, "Tech").click();
  await button(page, "Fintech in India").click();
  await expect(page.locator(".mk-company").first()).toContainText("India");
  await page.getByRole("button", { name: /Explore segments/ }).click();
  await expect(page.locator(".mk-bars")).toBeVisible();
  await page.getByRole("button", { name: /Review shortlist/ }).click();
  await expect(page.getByText("1 company selected")).toBeVisible();
});

test("a local saved EU search survives reload and a failed recheck before the date window moves", async ({ page }) => {
  const apiCalls = [];
  page.on("request", (r) => { if (new URL(r.url()).pathname.startsWith("/api/")) apiCalls.push(r.method()); });
  await page.clock.setFixedTime(new Date("2026-12-19T12:00:00Z"));
  await page.goto("/app/companies");
  await button(page, "EU projects").click();
  await button(page, "Upcoming projects").click();
  await expect(page.locator(".mk-company").first()).toBeVisible();
  await page.locator(".mk-saved summary").click();
  await button(page, "Save this search").click();
  await expect(page.locator(".mk-delta")).toContainText("0 new · 0 updated · 0 no longer shown");
  const saved = () => page.evaluate(() => localStorage.getItem("attainly.company-searches.v1"));
  const before = await saved();
  expect(JSON.parse(before)[0].rows.length).toBeGreaterThan(0);
  await page.reload();
  await page.locator(".mk-saved summary").click();
  await page.route("**/market/cordis.json", (route) => route.abort(), { times: 1 });
  await button(page, "Recheck").click();
  await expect(page.getByRole("alert")).toContainText("directory didn’t load");
  expect(await saved()).toBe(before);
  await page.clock.setFixedTime(new Date("2027-02-03T12:00:00Z"));
  await button(page, "Recheck").click();
  await expect(page.locator(".mk-delta")).toContainText(/[1-9]\d* new/);
  await button(page, "Show changes only").click();
  await expect(page.locator(".mk-company .mk-badge").first()).toHaveText("New match");
  await widths(page);
  await button(page, "Update comparison").click();
  await button(page, "Use current results").click();
  expect(await saved()).not.toBe(before);
  await expect(page.locator(".mk-delta")).toContainText("0 new · 0 updated · 0 no longer shown");
  await button(page, "Remove").click();
  await button(page, "Confirm removal").click();
  expect(await saved()).toBeNull();
  expect(apiCalls).toEqual([]);
});
