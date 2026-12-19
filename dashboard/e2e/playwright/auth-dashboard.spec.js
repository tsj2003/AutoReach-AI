import { expect, test } from "@playwright/test";

test("login clears an expired session without offering a fabricated demo account", async ({ page }) => {
  await page.goto("/app/login");
  await page.evaluate(() => {
    localStorage.setItem("autoreach_access_token", "stale-token");
    localStorage.setItem("autoreach_refresh_token", "stale-refresh");
  });

  await page.goto("/app/login");

  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expect(page.getByText("Session expired")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Use demo account" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(page.getByPlaceholder("you@company.com")).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem("autoreach_access_token"))).toBeNull();
});

test("anonymous visitors see a usable landing page and can start with a website", async ({ page }) => {
  await page.goto("/app/");
  await expect(page).toHaveURL(/\/app\/landing$/);
  const headline = page.getByRole("heading", { name: /Write it once.*Review every send/i });
  await expect(headline).toBeInViewport();
  await expect(headline).toHaveCSS("opacity", "1");
  expect((await headline.boundingBox()).height).toBeGreaterThan(42);
  await page.getByLabel("First name").fill("Ava");
  await expect(page.getByText("Hi Ava,")).toBeVisible();
  await page.getByLabel("Company website").fill("studio.example");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Create your workspace" })).toBeVisible();
  await expect(page.getByText(/choose whether to use studio\.example/i)).toBeVisible();
});
