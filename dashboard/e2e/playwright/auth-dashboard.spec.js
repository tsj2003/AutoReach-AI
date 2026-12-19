import { expect, test } from "@playwright/test";

test("login clears an expired session without offering a fabricated demo account", async ({ page }) => {
  await page.goto("/app/login");
  await page.evaluate(() => {
    localStorage.setItem("autoreach_access_token", "stale-token");
    localStorage.setItem("autoreach_refresh_token", "stale-refresh");
  });

  // Firefox can report two frame events for the same document and URL.
  // Count real reloads separately and reject any detour to a different URL.
  const loginUrl = new URL("/app/login", page.url()).href;
  const documents = [];
  const visited = new Set();
  page.on("request", (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) documents.push(request.url());
  });
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) visited.add(frame.url());
  });
  await page.goto("/app/login");

  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expect(page.getByText("Session expired")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Use demo account" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(page.getByPlaceholder("you@company.com")).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem("autoreach_access_token"))).toBeNull();
  expect(documents).toEqual([loginUrl]);
  expect([...visited]).toEqual([loginUrl]);
});

test("anonymous visitors see a usable landing page and can start with a website", async ({ page }) => {
  await page.goto("/app/");
  await expect(page).toHaveURL(/\/app\/landing$/);
  const headline = page.getByRole("heading", { name: /Write it once.*Review every send/i });
  await expect(headline).toBeInViewport();
  await expect(headline).toHaveCSS("opacity", "1");
  await expect(page.getByRole("link", { name: "Check opt-outs across exports" })).toHaveAttribute("href", "/app/agency.html");
  expect((await headline.boundingBox()).height).toBeGreaterThan(42);
  await page.getByLabel("First name").fill("Ava");
  await expect(page.getByText("Hi Ava,")).toBeVisible();
  await page.getByLabel("Company website").fill("studio.example");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Create your workspace" })).toBeVisible();
  await expect(page.getByText(/choose whether to use studio\.example/i)).toBeVisible();
});

test("reduced motion lays out the mobile landing page on the first resize frame", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/app/landing");
  const headline = page.getByRole("heading", { name: /Write it once.*Review every send/i });
  await expect(headline).toBeVisible();
  await headline.evaluate(async (heading) => {
    await document.fonts.ready;
    const site = heading.closest(".public-site");
    // Measure inside the resize event. A later Playwright assertion can miss a
    // one-frame transition from desktop padding and oversized desktop type.
    window.firstMobileFrame = new Promise((resolve) => {
      window.addEventListener("resize", () => resolve({
        inset: parseFloat(getComputedStyle(site).paddingLeft),
        height: heading.getBoundingClientRect().height,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }), { once: true });
    });
  });
  await page.setViewportSize({ width: 375, height: 812 });
  const frame = await page.evaluate(() => window.firstMobileFrame);
  expect(frame.inset).toBeLessThanOrEqual(24);
  expect(frame.height).toBeLessThan(220);
  expect(frame.overflow).toBe(0);
  await expect(headline).toBeInViewport();
});
