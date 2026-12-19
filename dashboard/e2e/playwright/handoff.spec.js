import { expect, test } from "@playwright/test";
import { readFile, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

test.beforeEach(async ({ page, baseURL }) => {
  const { origin, hostname } = new URL(baseURL);
  if (!["127.0.0.1", "localhost"].includes(hostname)) throw new Error("Use the local QA server.");
  await page.route("**/*", (r) => {
    const url = new URL(r.request().url());
    if (url.origin === origin || ["blob:", "file:"].includes(url.protocol)) return r.continue();
    return r.abort();
  });
});

async function download(page, name) {
  const done = page.waitForEvent("download");
  await page.getByText(name, { exact: true }).click();
  return done;
}

async function checkWidths(page) {
  for (const width of [320, 375, 768, 1280]) {
    await page.setViewportSize({ width, height: 860 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
}

test("the anonymous saved checker reconciles opt-outs without HTTP and clears sensitive results", async ({ page, context, browserName }) => {
  const directory = await mkdtemp(join(tmpdir(), "handoff-"));
  const browserErrors = [];
  page.on("pageerror", (e) => browserErrors.push(e.message));
  try {
    await page.goto("/app/landing");
    await page.getByText("What can I take with me?").click();
    await page.getByRole("link", { name: "Check a handoff" }).click();
    await expect(page.getByRole("heading", { name: "What’s missing after the move?" })).toBeVisible();
    await checkWidths(page);
    const saved = await download(page, "Save offline copy");
    const file = join(directory, saved.suggestedFilename());
    await saved.saveAs(file);
    // WebKit blocks file: navigation under setOffline. Deny network routes explicitly.
    await page.route(/^https?:/i, (route) => route.abort());
    if (browserName !== "webkit") await context.setOffline(true);
    const requests = [];
    context.on("request", (r) => { if (/^https?:/i.test(r.url())) requests.push(r.method()); });
    await page.goto(pathToFileURL(file).href);
    await expect(page.getByText("Offline copy", { exact: true })).toBeVisible();
    await page.getByText("Opt-out lists", { exact: true }).click();
    const csv = (content) => ({ name: "stops.csv", mimeType: "text/csv", buffer: Buffer.from(content) });
    await page.getByLabel("Original opt-outs").setInputFiles(csv(
      'Lead Email,Is Unsubscribed,Reply Message\r\nA@example.test,Yes,"A, B"\r\nb@example.test,1,"Private\r\ntext"\r\nc@example.test,0,Hello\r\n'));
    const button = page.getByRole("button", { name: "Compare opt-outs" });
    await expect(button).toBeDisabled();
    await page.getByLabel("Destination opt-outs").setInputFiles(csv("_id,value,source,createdAt\nfoo,b@example.test,user,2026-12-10"));
    await button.click();
    await expect(page.getByRole("heading", { name: "1 item needs review" })).toBeVisible();
    await expect(page.getByText("a@example.test", { exact: true })).toBeVisible();
    await expect(page.getByText("Private", { exact: true })).toHaveCount(0);
    await page.getByText("File details and checksums").click();
    await checkWidths(page);
    const summary = JSON.parse(await readFile(await (await download(page, "Save summary")).path(), "utf8"));
    expect(summary.counts.missing_stop).toEqual(1);
    expect(JSON.stringify(summary)).not.toContain("@example.test");
    const privateList = JSON.parse(await readFile(await (await download(page, "Save private review list")).path(), "utf8"));
    expect(privateList.actions[0].ref).toBe("a@example.test");
    expect(JSON.stringify(privateList)).not.toContain("Private");
    const blocked = await download(page, "Save missing opt-outs");
    expect(await readFile(await blocked.path(), "utf8")).toBe("suppressed_email\r\na@example.test\r\n");
    await page.getByLabel("Destination opt-outs").setInputFiles(csv("email\n@example.test"));
    await expect(page.getByText("a@example.test", { exact: true })).toHaveCount(0);
    await button.click();
    await expect(page.getByRole("alert")).toContainText("non-email rule");
    await expect(page.getByText("Save summary")).toBeHidden();
    await page.getByText("Clear files").click();
    await expect(button).toBeDisabled();
    expect(requests).toEqual([]);
    expect(browserErrors).toEqual([]);
  } finally {
    await context.setOffline(false);
    await rm(directory, { recursive: true, force: true });
  }
});
