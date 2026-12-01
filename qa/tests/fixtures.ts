// Author: benoitmarsot

import { test as base, expect } from "@playwright/test";
import type { APIResponse, Browser, BrowserContext, Locator, Page } from "@playwright/test";

export { expect };

export const RUN_ID = process.env.QA_RUN_ID ?? "manual";
export const API_URL = process.env.QA_API_URL ?? "http://127.0.0.1:8000";
export const USERS = ["benoit", "piotr"] as const;
export type User = typeof USERS[number];
export const authFile = (user: User) => `.auth/${user}.json`;

export function password(user: User): string {
  const value =
    process.env[`BRSMA_QA_PASSWORD_${user.toUpperCase()}`] ?? process.env.BRSMA_QA_PASSWORD ?? process.env.LA_BENOIT_PW;
  if (!value) throw new Error(`Set LA_BENOIT_PW (or BRSMA_QA_PASSWORD / BRSMA_QA_PASSWORD_${user.toUpperCase()}) before running the QA suite.`);
  return value;
}

let counter = 0;
/** Unique, run-scoped display name so reruns never collide with earlier records. */
export const qaName = (label: string) => `QA ${RUN_ID} ${label} ${++counter}`;
export const isoDate = (daysAgo = 0) => {
  const d = new Date(Date.now() - daysAgo * 86_400_000);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
};

export type Result = { status: number; body: any; headers: Record<string, string> };

/** Thin REST client that reuses the bearer token issued to the signed-in browser session. */
export class Api {
  constructor(private readonly page: Page, private readonly token: () => string | undefined) {}

  async call(method: string, path: string, options: { body?: unknown; headers?: Record<string, string>; auth?: boolean } = {}): Promise<Result> {
    const headers: Record<string, string> = { ...options.headers };
    if (options.auth !== false) headers.authorization = `Bearer ${this.token()}`;
    const response: APIResponse = await this.page.request.fetch(`${API_URL}/api/v1${path}`, {
      method, headers, ...(options.body === undefined ? {} : { data: options.body }),
    });
    const text = await response.text();
    let body: any = text;
    try { body = text ? JSON.parse(text) : null; } catch { /* non-JSON body */ }
    return { status: response.status(), body, headers: response.headers() };
  }
  get(path: string) { return this.call("GET", path); }
  post(path: string, body: unknown, key = crypto.randomUUID()) {
    return this.call("POST", path, { body, headers: { "Idempotency-Key": key } });
  }
  patch(path: string, body: unknown, version: number) {
    return this.call("PATCH", path, { body, headers: { "If-Match": `"${version}"` } });
  }
  /** Walks every cursor page of a list endpoint and returns the first matching item. */
  async find(path: string, match: (item: any) => boolean): Promise<any> {
    let cursor: string | null = null;
    do {
      const sep = path.includes("?") ? "&" : "?";
      const page: any = await this.ok("GET", `${path}${sep}limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
      const hit = page.items.find(match);
      if (hit) return hit;
      cursor = page.next_cursor;
    } while (cursor);
    return undefined;
  }
  /** POST/GET that must succeed; returns the parsed body. */
  async ok(method: "GET" | "POST" | "PATCH", path: string, body?: unknown, version?: number): Promise<any> {
    const result = method === "GET" ? await this.get(path)
      : method === "POST" ? await this.post(path, body) : await this.patch(path, body, version ?? 0);
    if (result.status >= 300) throw new Error(`${method} ${path} -> ${result.status}: ${JSON.stringify(result.body)}`);
    return result.body;
  }
}

export type Session = { user: User; page: Page; context: BrowserContext; api: Api };

/** Opens the workspace through the real Keycloak redirect, entering credentials only if SSO has no session. */
export async function signIn(page: Page, user: User): Promise<Api> {
  let token: string | undefined;
  page.on("request", (request) => {
    const header = request.headers().authorization;
    if (header?.startsWith("Bearer ") && request.url().includes("/api/")) token = header.slice(7);
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Sign in with Keycloak" }).click();
  const workspace = page.getByRole("heading", { name: "Portfolio workspace" });
  const username = page.locator("#username");
  await expect(workspace.or(username)).toBeVisible({ timeout: 30_000 });
  if (await username.isVisible()) {
    await username.fill(user);
    await page.locator("#password").fill(password(user));
    await page.locator("#kc-login").click();
  }
  await expect(workspace).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => token, { message: "UI did not call the API with a bearer token" }).toBeTruthy();
  return new Api(page, () => token);
}

async function openSession(browser: Browser, user: User): Promise<Session> {
  const context = await browser.newContext({ storageState: authFile(user), ignoreHTTPSErrors: true, viewport: { width: 1600, height: 1000 } });
  const page = await context.newPage();
  return { user, page, context, api: await signIn(page, user) };
}

/** `benoit` drives the default page (so failure screenshots/traces apply); `piotr` gets an isolated second context. */
export const test = base.extend<{ benoit: Session; piotr: Session }>({
  storageState: async ({}, use) => use(authFile("benoit")),
  benoit: async ({ page, context }, use) => {
    await use({ user: "benoit", page, context, api: await signIn(page, "benoit") });
  },
  piotr: async ({ browser }, use) => {
    const session = await openSession(browser, "piotr");
    await use(session);
    await session.context.close();
  },
});

// ---------- UI helpers ----------

export const section = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "Workspace sections" }).getByRole("button", { name, exact: true });
export const accountTab = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "Account sections" }).getByRole("button", { name, exact: true });
export const panel = (page: Page, title: string) =>
  page.locator("section.panel").filter({ has: page.getByRole("heading", { level: 2, name: title, exact: true }) });

/** Scrolls an infinite list's load marker until the target row is rendered. */
export async function scrollUntil(container: Locator, target: Locator) {
  for (let i = 0; i < 60 && !(await target.count()); i++) {
    const marker = container.locator(".scroll-marker").last();
    if (await marker.count()) await marker.scrollIntoViewIfNeeded();
    await container.page().waitForTimeout(250);
  }
  await expect(target).toBeVisible();
}

/** Opens an account from the list; switching sections first forces the list to reload. */
export async function openAccount(page: Page, name: string) {
  await section(page, "Households").click();
  await section(page, "Accounts").click();
  const open = page.getByRole("button", { name: `Open ${name}`, exact: true });
  await scrollUntil(panel(page, "Accounts"), open);
  await open.click();
  await expect(page.getByRole("heading", { level: 2, name, exact: true })).toBeVisible();
}

// ---------- exact decimal arithmetic (no floating point for money) ----------

const SCALE = 12;
const ONE = 10n ** BigInt(SCALE);
/** Parses an API decimal string into a 12-fractional-digit fixed-point bigint. */
export function dec(value: string | number): bigint {
  const text = String(value);
  const negative = text.startsWith("-");
  const [whole, fraction = ""] = text.replace(/^[-+]/, "").split(".");
  const scaled = BigInt((whole || "0") + fraction.padEnd(SCALE, "0").slice(0, SCALE));
  return negative ? -scaled : scaled;
}
export const mul = (a: bigint, b: bigint) => (a * b) / ONE;

// ---------- data builders (REST) ----------

export async function createAccount(api: Api, label: string, tax: "TAXABLE" | "IRA" = "IRA", householdId: string | null = null) {
  const account = await api.ok("POST", "/accounts", { name: qaName(label), tax_status: tax, household_id: householdId, external_reference: null });
  const sleeves = await api.ok("GET", `/accounts/${account.id}/sleeves`);
  return { account, sleeve: sleeves.items.find((s: any) => s.is_default) };
}

export async function post(api: Api, accountId: string, body: Record<string, unknown>) {
  return api.ok("POST", `/accounts/${accountId}/transactions`, { source: "QA", external_event_id: null, trade_date: isoDate(7), ...body });
}

/** Returns an ACTIVE catalog security with a fresh price, preferring the given tickers. */
export async function pricedSecurity(api: Api, accountId: string, symbols = ["IBM", "NVDA", "BLK"]) {
  for (const symbol of symbols) {
    const found = await api.ok("GET", `/securities?symbol=${symbol}&limit=1`);
    const security = found.items.find((s: any) => s.status === "ACTIVE");
    if (!security) continue;
    const price = await api.get(`/accounts/${accountId}/securities/${security.id}/price`);
    if (price.status === 200) return { security, price: price.body.price as string };
  }
  throw new Error(`No active, priced security among ${symbols.join(", ")}`);
}

export async function publishedModel(api: Api, securityId: string, weight = "0.5") {
  const model = await api.ok("POST", "/models", { name: qaName("Model"), description: "QA automation" });
  const cash = (1 - Number(weight)).toFixed(2);
  const draft = await api.ok("POST", `/models/${model.id}/versions`, { allocations: [
    { asset_type: "CASH", security_id: null, target_weight: cash, tolerance: "0.01" },
    { asset_type: "SECURITY", security_id: securityId, target_weight: weight, tolerance: "0.01" },
  ] });
  const published = await api.ok("POST", `/models/${model.id}/versions/${draft.id}/publish`, {});
  return { model, version: published };
}

export async function assign(api: Api, accountId: string, sleeveId: string, versionId: string) {
  return api.ok("POST", `/accounts/${accountId}/sleeves/${sleeveId}/model-assignments`,
    { model_version_id: versionId, minimum_cash_amount: "0", minimum_cash_weight: "0" });
}
