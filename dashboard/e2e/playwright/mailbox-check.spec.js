import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

// Local UI contract. The HTTP/storage suite exercises the actual endpoints.
test("owner can verify one round trip and recover a lost response on a phone", async ({ page, baseURL }) => {
  const origin = new URL(baseURL).origin;
  if (!["localhost", "127.0.0.1"].includes(new URL(baseURL).hostname)) throw new Error("Local test only");
  const calls = [];
  const faults = [];
  page.on("pageerror", (e) => faults.push(e.message));
  const mailboxes = ["active", "paused"].map((status, i) => ({
    id: String(i), email_address: `workspace-${status}-owner@example.test`, provider: "gmail", status,
    ready_for_campaign: !i, max_emails_per_day: 10, emails_sent_today: 0,
  }));
  const summary = { day: "2026-12-19", live: true, can_start: true, senders: ["0"], recipients: ["0", "1"],
    check: null, body: "A one-time test.", reply: "Test reply." };
  const at = "2030-02-05T11:00:00+00:00";
  let access = {sender_id: "0", gmail: "unverified", calendar: "not_checked", checked_at: at};
  let timeFailure = 503;
  await page.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === "/api/mailboxes" && request.method() === "GET") return route.fulfill({ json: mailboxes });
    if (!url.pathname.startsWith("/api/mailbox-check")) {
      if (url.pathname.startsWith("/api/") && request.method() !== "GET" && url.pathname !== "/api/auth/signup") {
        faults.push(url.pathname); return route.abort();
      }
      return route.continue();
    }
    if (request.method() === "GET") return route.fulfill({ json: summary });
    const action = url.pathname.split("/").at(-1);
    calls.push(action);
    const payload = request.postDataJSON();
    if (action === "access") {
      expect(payload).toEqual({sender_id: "0"});
      return route.fulfill({json: access});
    }
    if (action === "send") {
      expect(payload).toEqual({ day: summary.day, sender_id: "0", recipient_id: "1", confirmed: true });
      summary.check = { id: "mck_test", sender_id: "0", recipient_id: "1", state: "sent", accepted: true, replied: false,
        updated_at: at, subject: "Attainly mailbox check sample" };
      summary.can_start = false;
      mailboxes[0].emails_sent_today = 1;
      return route.abort();
    }
    if (action === "reply") Object.assign(summary.check, {state: "replied", replied: true, classification: "interested",
      triage: "model", draft_ready: true});
    if (action === "times") {
      if (timeFailure) return route.fulfill({status: timeFailure, json: {detail: timeFailure === 409
        ? "Ask your administrator to enable the Google Calendar API in the Google Cloud project used for Gmail."
        : "untrusted-provider-error"}});
      return route.fulfill({ json: {slots: [{start_iso: at}]} });
    }
    if (action === "invite") {
      expect(payload).toEqual({start_iso: at, timezone: expect.any(String), confirmed: true});
      Object.assign(summary.check, {state: "invited", calendar_start: at});
    }
    if (action === "cancel") {
      expect(payload).toEqual({confirmed: true});
      summary.check.state = "cancelled";
    }
    return route.fulfill({ json: summary });
  });
  await page.goto("/app/signup");
  await page.getByLabel("Company name").fill("Examples");
  await page.getByLabel("Full name").fill("Mailbox Owner");
  await page.getByLabel("Work email").fill(`check-${randomUUID()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill(randomUUID());
  await page.getByRole("button", {name: "Start 7-day Pro trial"}).click();
  await expect(page.getByRole("heading", {name: "New campaign"})).toBeVisible();
  await page.goto("/app/operations/mailboxes");
  const button = (name) => page.getByRole("button", {name, exact: true});
  const fits = async () => {
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 880 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
    await page.setViewportSize({width: 390, height: 844});
  };
  await expect(page.getByLabel("Send from")).toHaveValue("0");
  await expect(page.getByLabel("Receive in")).toHaveValue("1");
  await expect(button("Send one test email")).toBeDisabled();
  await expect(page.getByText("Gmail permissions saved")).toBeVisible();
  const verify = page.getByRole("button", {name: /^Check Google access for /});
  await expect(verify).toHaveCount(1);
  await expect(verify).toHaveAccessibleName("Check Google access for " + mailboxes[0].email_address);
  expect(calls).toEqual([]);
  await verify.click();
  await expect(page.getByText(/Calendar was not checked/)).toBeVisible();
  access = {...access, gmail: "verified", calendar: "disabled"};
  await verify.click();
  await expect(page.getByText(/enable the Google Calendar API/)).toBeVisible();
  access = {...access, calendar: "permission_required"};
  await verify.click();
  await expect(page.getByText(/allow Calendar availability/)).toBeVisible();
  access = {...access, calendar: "verified"};
  await verify.click();
  await expect(page.getByText(/Google Calendar availability verified/)).toBeVisible();
  await expect(page.getByText(/No email sent or event created/)).toBeVisible();
  await expect(button("Send one test email")).toBeDisabled();
  await fits();
  await button("Refresh result").click();
  await expect(page.getByText(/Google Calendar availability verified/)).toHaveCount(0);
  await page.getByText("Preview the test email").click();
  await expect(page.getByText(summary.body)).toBeVisible();
  await fits();
  await page.getByLabel(/I control both accounts/).check();
  await button("Send one test email").click();
  await expect(page.getByText("Gmail accepted the email")).toBeVisible();
  await expect(page.getByText(/Connection interrupted/)).toBeVisible();
  await expect(button("Send one test email")).toHaveCount(0);
  await expect(button("Send temporary invite")).toHaveCount(0);
  await page.reload();
  await button("Check for test reply").click();
  await expect(page.getByText(/AI classification · interested/)).toBeVisible();
  await button("Find available times").click();
  await expect(page.getByText(/No invitation was requested/)).toBeVisible();
  await expect(page.getByText(/untrusted-provider-error/)).toHaveCount(0);
  timeFailure = 409;
  await button("Find available times").click();
  await expect(page.getByText(/enable the Google Calendar API/)).toBeVisible();
  await expect(button("Send temporary invite")).toHaveCount(0);
  timeFailure = null;
  await button("Find available times").click();
  await expect(button("Send temporary invite")).toHaveCount(0);
  await page.locator(".mail-check [aria-pressed=false]").click();
  await fits();
  await button("Send temporary invite").click();
  await expect(page.getByText("Test event verified on Google Calendar")).toBeVisible();
  await button("Check event status").click();
  await button("Cancel test event").click();
  await expect(page.getByText("Test event removed")).toBeVisible();
  await expect(button("Cancel test event")).toHaveCount(0);
  await verify.click();
  await expect(page.getByText(/Google Calendar availability verified/)).toBeVisible();
  await expect(page.getByText("Test event removed")).toBeVisible();
  await expect(button("Send one test email")).toHaveCount(0);
  await expect(button("Resume")).toBeVisible();
  expect(faults).toEqual([]);
  expect(calls).toEqual(["access","access","access","access","send","reply","times","times","times","invite","verify","cancel","access"]);
});
