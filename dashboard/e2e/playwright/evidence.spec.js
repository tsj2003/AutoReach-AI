import { test, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

async function fit(page) {
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({width, height: 864});
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
}

test("priced interest, anonymous folder report, fixed denominator, CSV and closure", async ({ page, browser, baseURL }) => {
  const target = new URL(baseURL);
  if (!["127.0.0.1", "localhost"].includes(target.hostname)) throw new Error("Run only in the isolated lab");
  const errors = [], writes = [];
  const protect = async p => {
    p.on("pageerror", error => errors.push(error.message));
    p.on("request", req => {
      const path = new URL(req.url()).pathname;
      if (req.method() === "POST") writes.push(path);
    });
    await p.route("**/*", route => {
      const u = new URL(route.request().url());
      return u.origin === target.origin || u.protocol === "data:" ? route.continue() : route.abort();
    });
  };
  await protect(page);
  const click = name => page.getByRole("button", {name, exact: true}).click({timeout: 8000});
  await page.goto("/app/landing");
  await page.getByRole("link", {name:"Review agency pilot"}).click();
  await page.getByLabel("Company name").fill("Evidence");
  await page.getByLabel("Work email").fill("evidence-" + randomUUID() + "@example.test");
  await page.getByLabel("Password", {exact:true}).fill(randomUUID());
  await click("Start 7-day Pro trial");
  await expect(page.getByRole("heading", {name: "Check one client handoff"})).toBeVisible();
  await page.getByLabel(/considering the US/).check();
  await click("Register interest");
  await expect(page.getByText(/Active request from/)).toBeVisible();
  await page.reload();
  await click("Withdraw request");
  await expect(page.getByText("Request withdrawn.")).toBeVisible();
  await fit(page);
  await page.getByRole("link", {name:"Campaign results", exact:true}).click();
  await expect(page.getByText("No accepted campaign emails yet")).toBeVisible();
  await page.getByRole("link", {name:"Inbox placement", exact:true}).click();
  await click("New panel");
  await page.getByLabel("Panel reference").fill("run-a");
  await page.getByLabel("Personal Gmail").fill("2");
  await page.getByLabel("Microsoft 365").fill("1");
  await page.getByLabel(/Every participant/).check();
  await fit(page);
  await click("Create panel");
  await expect(page.getByText("0 of 3 reported")).toBeVisible();
  await page.getByText(/Get private report links/).click();
  const links = page.getByLabel(/^Private report link/);
  await expect(links).toHaveCount(3);
  await fit(page);
  const link = await links.first().inputValue();
  const second = await links.last().inputValue();
  expect(link).not.toBe(second);
  expect(new URL(link).origin).toBe(target.origin);
  expect(new URL(link).search).toBe("");
  const guest = await browser.newPage({ viewport: {width: 320, height: 800} });
  await protect(guest);
  try {
    await guest.goto(link);
    await guest.getByLabel("Your mailbox provider").selectOption("gmail");
    await guest.getByLabel("Main inbox", {exact:true}).check();
    await guest.getByLabel(/I checked this mailbox/).check();
    await fit(guest);
    const observation = guest.waitForRequest(r => r.url().endsWith("/api/evidence/observe"));
    await guest.getByRole("button", {name: "Submit once"}).click();
    const headers = await (await observation).allHeaders();
    expect(headers.authorization || headers.cookie || headers.referer).toBeFalsy();
    await expect(guest.getByText("Report recorded")).toBeVisible();
    await click("Refresh reports");
    await expect(page.getByText("1 of 3 reported")).toBeVisible();
    await expect(links).toHaveCount(2);
    await expect(page.getByText(/33–100% of planned slots/)).toBeVisible();
    const download = page.waitForEvent("download");
    await page.getByRole("link", {name:"Download results"}).click();
    const raw = await readFile(await (await download).path(), "utf8");
    expect(raw).toContain("gmail,inbox,");
    expect(raw).toContain("microsoft365,unreported,");
    expect(raw).not.toContain(link.split("#")[1]);
    expect(raw).not.toContain("@");
    await click("Close panel");
    await click("Confirm close");
    await expect(page.getByText("Review responses")).toBeVisible();
    await expect(links).toHaveCount(0);
    await guest.goto(second);
    await guest.getByLabel("Your mailbox provider").selectOption("microsoft365");
    await guest.getByLabel("Spam or junk", {exact:true}).check();
    await guest.getByLabel(/I checked this mailbox/).check();
    await guest.getByRole("button", {name: "Submit once"}).click();
    await expect(guest.getByRole("alert")).toContainText("closed or expired");
  } finally { await guest.close(); }
  expect(writes.every(p => p === "/api/auth/signup" || p.startsWith("/api/evidence/"))).toBeTruthy();
  expect(errors).toEqual([]);
});


test("read disclosures, request review and grant only selected access on mobile", async ({ page, baseURL }) => {
  const target = new URL(baseURL);
  if (!["127.0.0.1", "localhost"].includes(target.hostname)) throw new Error("Use an isolated local app.");
  const choices = [], problems = [];
  page.on("pageerror", error => problems.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), u = new URL(request.url());
    if (u.origin !== target.origin) return route.abort();
    if (u.pathname === "/api/mailboxes/connect/start") {
      choices.push(request.postDataJSON());
      return route.fulfill({ status: 503, json: { detail: "Offline lab" } });
    }
    return route.continue();
  });
  await page.goto("/app/landing");
  await page.getByRole("link", {name:"Privacy and data use"}).click();
  await expect(page.getByRole("heading", {name:"Google connections"})).toBeVisible();
  await fit(page);
  const email = "review-" + randomUUID() + "@example.test", password = randomUUID();
  await page.goto("/app/signup");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", {exact:true}).fill(password);
  await page.getByRole("button",{name:"Start 7-day Pro trial"}).click();
  await expect(page).toHaveURL(/\/explore/);
  await page.goto("/app/privacy");
  await page.getByLabel(/I want a review/).check();
  await page.getByRole("button",{name:"Request removal review"}).click();
  await expect(page.getByText(/Removal request recorded/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/Removal request recorded/)).toBeVisible();
  await fit(page);
  await page.goto("/app/operations/mailboxes");
  await page.setViewportSize({width:320,height:600});
  const open = page.getByRole("button",{name:"Connect Gmail", exact:true});
  const modal = page.getByRole("dialog");
  await open.click();
  await expect(modal).toBeVisible();
  await expect(modal.getByText(/read all mail/)).toBeVisible();
  await expect(modal.getByLabel(/Include Google Calendar/)).not.toBeChecked();
  await modal.getByRole("button",{name:"Cancel"}).click();
  await expect(modal).not.toBeVisible();
  expect(choices).toEqual([]);
  for (const calendar of [false,true]) {
    await open.click();
    if (calendar) await modal.getByLabel(/Include Google Calendar/).check();
    if (calendar) await expect(modal.getByText(/change|edit events/)).toBeVisible();
    expect(await modal.evaluate(d => d.scrollWidth <= d.clientWidth)).toBeTruthy();
    const posted = page.waitForResponse(r => r.url().endsWith("/api/mailboxes/connect/start"));
    await modal.getByRole("button",{name:"Continue to Google"}).click();
    await posted;
    await expect(page.getByRole("alert")).toContainText("Google connection is unavailable");
    expect(choices.at(-1)).toEqual({gmail_only: !calendar, redirect_uri: target.origin + "/api/mailboxes/connect/callback"});
  }
  expect(choices).toHaveLength(2);
  expect(problems).toEqual([]);
});
