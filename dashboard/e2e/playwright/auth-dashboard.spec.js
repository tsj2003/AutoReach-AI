import { expect, test } from "@playwright/test";

test("login page clears stale tokens and does not offer a fabricated demo account", async ({ page }) => {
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

test("protected dashboard redirects anonymous visitors to landing", async ({ page }) => {
  await page.goto("/app/");

  await expect(page).toHaveURL(/\/app\/landing$/);
  await expect(page.getByText("deliverability-first outbound")).toBeVisible();
});
