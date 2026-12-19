import { createHash, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

// Use the local FastAPI app and its real SQLite store. These checks do not
// require a mailbox, a model or a working internet connection.
test.beforeEach(async ({ page, baseURL }) => {
  const origin = new URL(baseURL).origin;
  if (!["localhost", "127.0.0.1"].includes(new URL(baseURL).hostname)) {
    throw new Error("Run campaign tests against a local disposable workspace.");
  }
  await page.route("**/*", (route) => new URL(route.request().url()).origin === origin
    ? route.continue() : route.abort());
});

async function createUser(page) {
  const email = `workflow-${randomUUID().slice(0, 8)}@example.test`;
  const password = randomUUID();
  await page.goto("/app/signup");
  await page.getByLabel("Company name").fill("Workshop Studio");
  await page.getByLabel("Full name").fill("Taylor");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Start 7-day Pro trial" }).click();
  await expect(page.getByRole("heading", { name: "New campaign" })).toBeVisible();
  return { email, password };
}

async function checkWidths(page) {
  for (const width of [320, 375, 768, 844, 1024, 1440]) {
    await page.setViewportSize({ width, height: width === 844 ? 390 : 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
}

test("a saved sequence, 1,000 contacts and an export survive login, edits and a failed sync", async ({ page }) => {
  test.setTimeout(75000);
  const faults = [];
  page.on("pageerror", (e) => faults.push(e.message));
  const user = await createUser(page);
  await checkWidths(page);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const link = (name) => page.getByRole("link", { name, exact: true });
  const draft = "Hi {first_name},\n\nHere are the workshop notes you requested. Would you like the planning template too?";
  await page.getByLabel("Campaign name").fill("Workshop follow-up");
  await page.getByLabel("Who is this for?").fill("Workshop attendees who opted in");
  await page.getByLabel("What do you offer?").fill("A planning template for your next workshop.");
  await page.getByLabel("Monthly budget").fill("185.25");
  await button("Draft from offer").click();
  await expect(page.getByLabel("Email body")).toHaveValue(/planning template/);
  await page.getByLabel("Subject").fill("Your workshop notes");
  await page.getByLabel("Email body").fill(draft);
  await button("Add a follow-up").click();
  await page.getByLabel("Subject").last().fill("One more resource");
  await page.getByLabel("Email body").last().fill("Hi {first_name}, would a copy of our checklist help?");
  await page.getByLabel("Days after the previous email").fill("4");
  await button("Save & add contacts").click();
  await expect(page.getByRole("heading", { name: "Add contacts" })).toBeVisible();
  const contacts = Array.from({ length: 1000 }, (_, n) => `person${n}@example.test,Person ${n},Workshop,Attendee`);
  await page.getByLabel("Contact list").setInputFiles({
    name: "invited.csv", mimeType: "text/csv",
    buffer: Buffer.from(["email,name,company,title", ...contacts].join("\n")),
  });
  await expect(page.getByText(/Loaded 1000,/)).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/1000 of 1000 contacts have email/)).toBeVisible();
  const rows = page.getByRole("region", { name: "Campaign contacts" }).locator("tbody tr");
  await expect(rows).toHaveCount(50);
  await button("Load more").click();
  await expect(rows).toHaveCount(100);
  await checkWidths(page);
  await link("Review campaign").click();
  await expect(page.getByText("Paused", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Your workshop notes" })).toBeVisible();
  await expect(page.getByText(/Here are the workshop notes/)).toBeVisible();
  await expect(page.getByText(/Follow-up 1.*4 days/)).toBeVisible();
  await expect(page.getByText("$185.25", { exact: true })).toBeVisible();
  await page.getByLabel("I have permission").check();
  await expect(button("Activate & prepare drafts")).toBeDisabled();
  await expect(link("Connect Gmail")).toBeVisible();
  await checkWidths(page);
  const download = page.waitForEvent("download");
  await button("Export campaign").click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^attainly-.+\.json$/);
  const snapshot = JSON.parse(await readFile(await file.path(), "utf8"));
  expect(snapshot.campaign[0]).toMatchObject({ status: "paused", monthly_budget_cents: 18525 });
  expect(snapshot.campaign[0]).not.toHaveProperty("body_template");
  expect(snapshot.contacts).toHaveLength(1000);
  for (const [section, manifest] of Object.entries(snapshot.manifest)) {
    expect(snapshot[section]).toHaveLength(manifest.rows);
    const hash = createHash("sha256");
    for (const row of snapshot[section]) hash.update(JSON.stringify(row) + "\n");
    expect(hash.digest("hex")).toBe(manifest.sha256);
  }

  const syncResponse = page.waitForResponse((r) => r.url().endsWith("/poll-replies"));
  await button("Check for replies").click();
  const sync = await syncResponse;
  if (!sync.ok() || !(await sync.json()).ok) await expect(page.getByRole("alert")).toBeVisible();
  await expect(button("Check for replies")).toBeEnabled();
  await expect(link("Edit message & budget")).toBeVisible();
  await link("Edit message & budget").click();
  await expect(page.getByLabel("Email body").first()).toHaveValue(draft);
  await page.getByLabel("Monthly budget").fill("92.12");
  await page.getByLabel("Subject").first().fill("Updated workshop notes");
  await button("Save changes").click();
  await expect(page.getByRole("heading", { name: "Updated workshop notes" })).toBeVisible();
  await button("Sign out").click();
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await button("Sign in").click();
  await link("Workshop follow-up").click();
  await expect(page.getByText("$92.12", { exact: true })).toBeVisible();
  await expect(page.getByText(/Follow-up 1.*4 days/)).toBeVisible();
  await expect(link("Contacts (1000)")).toBeVisible();
  await link("Connect Gmail").click();
  await expect(page.getByRole("heading", { name: "No mailboxes connected" })).toBeVisible();
  await link("Back to campaign review").click();
  await expect(page.getByRole("heading", { name: "Updated workshop notes" })).toBeVisible();
  await link("Open inbox").click();
  await expect(page.getByText(/No replies recorded yet/)).toBeVisible();
  await button("Unmatched in workspace").click();
  await expect(page.getByText("No unmatched replies.")).toBeVisible();
  // Use the two actual browser downloads, including the changed budget and
  // sequence. The checker must reject corruption and clear the earlier verdict.
  await link("Back to campaign").click();
  const secondDownload = page.waitForEvent("download");
  await button("Export campaign").click();
  const nextFile = await secondDownload;
  const next = JSON.parse(await readFile(await nextFile.path(), "utf8"));
  expect(next.campaign[0].monthly_budget_cents).toBe(9212);
  expect(Date.parse(next.campaign[0].exported_at)).toBeGreaterThan(Date.parse(snapshot.campaign[0].exported_at));
  await link("Compare exports and opt-outs").click();
  const original = page.getByLabel("Original campaign export");
  const newer = page.getByLabel("Newer export");
  const asFile = (data) => ({ name: "export.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(data)) });
  await original.setInputFiles(await file.path());
  await newer.setInputFiles(await nextFile.path());
  await button("Check records").click();
  await expect(page.getByText("Both manifests matched.", { exact: false })).toBeVisible();
  await expect(page.getByText("1,000", { exact: true })).toBeVisible();
  await checkWidths(page);
  await original.setInputFiles(await nextFile.path());
  await newer.setInputFiles(await file.path());
  await button("Check records").click();
  await expect(page.getByRole("alert")).toContainText("earlier");
  await expect(button("Save summary")).toBeHidden();
  next.contacts[0].email = "edited@example.test";
  await newer.setInputFiles(asFile(next));
  await button("Check records").click();
  await expect(page.getByRole("alert")).toContainText("Checksum mismatch in contacts");
  await expect(button("Save summary")).toBeHidden();
  expect(faults).toEqual([]);
});

test("mobile navigation is keyboard usable and declined Google access is explained", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await createUser(page);
  const menu = page.getByRole("button", { name: "Menu" });
  await menu.focus();
  await page.keyboard.press("Enter");
  await page.getByRole("link", { name: "Mailboxes", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Mailboxes", exact: true })).toBeVisible();
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await page.goto("/app/operations/mailboxes?error=access_denied");
  await expect(page.getByRole("alert")).toContainText("declined or blocked");
  await expect(page.getByRole("alert")).not.toContainText("Testing");
  await expect(page.getByRole("button", { name: "Connect Gmail" })).toBeEnabled();
  await checkWidths(page);
});
