// Author: benoitmarsot

import { API_URL, USERS, expect, password, signIn, test } from "./fixtures";

test.describe("Authentication and session", () => {
  test("TC-AUTH-01 signed-out visitor sees the Keycloak sign-in entry point", { tag: "@smoke" }, async ({ browser }) => {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Sign in to BRSMA" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign in with Keycloak" })).toBeEnabled();
    await expect(page.getByRole("heading", { name: "Portfolio workspace" })).toHaveCount(0);
    await context.close();
  });

  for (const [index, user] of USERS.entries()) {
    test(`TC-AUTH-0${index + 2} ${user} signs in through the Keycloak form and sees their name`, { tag: "@smoke" }, async ({ browser }) => {
      const context = await browser.newContext({ ignoreHTTPSErrors: true, storageState: { cookies: [], origins: [] } });
      const page = await context.newPage();
      await page.goto("/");
      await page.getByRole("button", { name: "Sign in with Keycloak" }).click();
      await expect(page).toHaveURL(/\/realms\/brsma\//);
      await page.locator("#username").fill(user);
      await page.locator("#password").fill(password(user));
      await page.locator("#kc-login").click();
      await expect(page.getByRole("heading", { name: "Portfolio workspace" })).toBeVisible({ timeout: 30_000 });
      await expect(page.locator("summary", { hasText: user })).toBeVisible();
      await context.close();
    });
  }

  test("TC-AUTH-04 wrong password is rejected by Keycloak", async ({ browser }) => {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await page.goto("/");
    await page.getByRole("button", { name: "Sign in with Keycloak" }).click();
    await page.locator("#username").fill("benoit");
    await page.locator("#password").fill(`wrong-${crypto.randomUUID()}`);
    await page.locator("#kc-login").click();
    await expect(page.getByText(/invalid username or password/i)).toBeVisible();
    await expect(page).toHaveURL(/\/realms\/brsma\//);
    await context.close();
  });

  test("TC-AUTH-05 sign out ends the session and returns to the sign-in screen", async ({ browser }) => {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await signIn(page, "benoit");
    await page.locator("summary", { hasText: "benoit" }).click();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("button", { name: "Sign in with Keycloak" })).toBeVisible({ timeout: 30_000 });
    // The SSO session must be gone: signing in again must ask for credentials.
    await page.getByRole("button", { name: "Sign in with Keycloak" }).click();
    await expect(page.locator("#username")).toBeVisible();
    await context.close();
  });

  test("TC-AUTH-06 API rejects missing and forged bearer tokens", { tag: "@smoke" }, async ({ request }) => {
    const missing = await request.get(`${API_URL}/api/v1/accounts`);
    expect(missing.status()).toBe(401);
    const forged = await request.get(`${API_URL}/api/v1/accounts`, { headers: { authorization: "Bearer not.a.jwt" } });
    expect(forged.status()).toBe(401);
    const body = await forged.json();
    expect(body.request_id).toBeTruthy();
  });

  test("TC-AUTH-07 theme preference toggles and survives reload", async ({ benoit: { page } }) => {
    const html = page.locator("html");
    const before = await html.getAttribute("data-theme");
    await page.locator("summary", { hasText: "benoit" }).click();
    await page.getByRole("button", { name: /Dark mode|Light mode/ }).click();
    const after = before === "dark" ? "light" : "dark";
    await expect(html).toHaveAttribute("data-theme", after);
    await page.reload();
    await expect(html).toHaveAttribute("data-theme", after);
    await page.evaluate(() => localStorage.removeItem("brsma-theme"));
  });
});
