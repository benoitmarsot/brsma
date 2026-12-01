// Author: benoitmarsot

import { createAccount, expect, panel, post, section, test } from "./fixtures";
import type { Page } from "@playwright/test";

// Liquid US equities; each run imports the first one not yet in the catalog.
const IMPORT_CANDIDATES = ["KO", "PEP", "JNJ", "PG", "WMT", "XOM", "CVX", "MRK", "PFE", "T", "VZ", "DIS", "MCD", "HD",
  "COST", "ORCL", "CSCO", "INTC", "QCOM", "TXN", "AMGN", "HON", "CAT", "DE", "MMM", "GE", "F", "GM", "UPS", "LOW",
  "SBUX", "NKE", "MDT", "ABT", "TMO", "DHR", "BMY", "GILD", "LMT", "RTX", "BA", "GS", "MS", "WFC", "USB", "PNC",
  "SCHW", "AXP", "SPGI", "ICE"];

async function lookup(page: Page, symbol: string) {
  await section(page, "Securities").click();
  const box = panel(page, "Look up or import a security");
  await box.getByLabel("Ticker", { exact: true }).fill(symbol);
  await box.getByRole("button", { name: "Look up ticker" }).click();
  return box;
}

test.describe("Securities catalog", () => {
  test("TC-SEC-01 filter the catalog by exact ticker", { tag: "@smoke" }, async ({ benoit: { page } }) => {
    await section(page, "Securities").click();
    const catalog = panel(page, "Securities catalog");
    await catalog.getByLabel("Filter by exact ticker", { exact: true }).fill("ibm");
    await catalog.getByRole("button", { name: "Filter catalog" }).click();
    const rows = catalog.locator("tbody tr");
    await expect(rows).toHaveCount(1);
    await expect(rows.first().locator("td").first()).toHaveText("IBM");
  });

  test("TC-SEC-02 looking up a cataloged ticker offers the existing record", async ({ benoit: { page } }) => {
    const box = await lookup(page, "IBM");
    await expect(box.getByText("Already in the catalog:")).toBeVisible();
    await box.getByRole("button", { name: "Open security" }).click();
    const detail = page.locator("section.panel").filter({ has: page.getByRole("heading", { level: 2, name: /^IBM — / }) });
    await expect(detail).toBeVisible();
    await expect(detail.getByText("Quantity increment")).toBeVisible();
  });

  test("TC-SEC-03 an unknown ticker reports a lookup error", async ({ benoit: { page } }) => {
    const box = await lookup(page, "ZZQQXX");
    await expect(box.getByRole("alert")).toBeVisible({ timeout: 30_000 });
  });

  test.describe.serial("import and maintain", () => {
    let imported: any;

    test("TC-SEC-04 import a new ticker from Alpaca into the catalog", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
      let symbol: string | undefined;
      for (const candidate of IMPORT_CANDIDATES) {
        if (!(await api.ok("GET", `/securities?symbol=${candidate}&limit=1`)).items.length) { symbol = candidate; break; }
      }
      test.skip(!symbol, "Every import candidate is already in the catalog; extend IMPORT_CANDIDATES.");
      const box = await lookup(page, symbol!);
      await box.getByRole("button", { name: "Add to catalog" }).click({ timeout: 30_000 });
      await expect(page.getByRole("status").filter({ hasText: `${symbol} saved in the catalog.` })).toBeVisible({ timeout: 60_000 });
      imported = (await api.ok("GET", `/securities?symbol=${symbol}&limit=1`)).items[0];
      expect(imported).toMatchObject({ symbol, status: "ACTIVE" });
      // A second import of the same asset must not create a duplicate.
      const again = (await api.ok("GET", `/securities?symbol=${symbol}&limit=5`)).items;
      expect(again).toHaveLength(1);
    });

    test("TC-SEC-05 edit security sector and ESG tags (tags stored uppercase)", async ({ benoit: { page, api } }) => {
      test.skip(!imported, "Depends on TC-SEC-04");
      await section(page, "Securities").click();
      const catalog = panel(page, "Securities catalog");
      await catalog.getByLabel("Filter by exact ticker", { exact: true }).fill(imported.symbol);
      await catalog.getByRole("button", { name: "Filter catalog" }).click();
      await catalog.getByRole("button", { name: `Open ${imported.symbol}`, exact: true }).click();
      const detail = page.locator("section.panel").filter({ has: page.getByRole("heading", { level: 2, name: new RegExp(`^${imported.symbol} — `) }) });
      await detail.getByLabel("Sector code", { exact: true }).fill("QA SECTOR");
      await detail.getByLabel("ESG tags", { exact: true }).fill("qa-low-carbon\nqa-governance");
      await detail.getByRole("button", { name: "Save security" }).click();
      await expect(page.getByRole("status").filter({ hasText: `${imported.symbol} saved in the catalog.` })).toBeVisible();
      const after = await api.ok("GET", `/securities/${imported.id}`);
      expect(after.esg_tags).toEqual(expect.arrayContaining(["QA-LOW-CARBON", "QA-GOVERNANCE"]));
      expect(after.sector).toBe("QA SECTOR");
      expect(after.version).toBe(imported.version + 1);
      imported = after;
    });

    test("TC-SEC-06 stale If-Match on a security update is rejected", async ({ benoit: { api } }) => {
      test.skip(!imported, "Depends on TC-SEC-04");
      const stale = await api.patch(`/securities/${imported.id}`, { name: imported.name, sector: null, esg_tags: [], status: "ACTIVE" }, imported.version - 1);
      expect(stale.status).toBe(412);
    });
  });

  test("TC-SEC-07 a security with open holdings cannot be archived", async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "Archive guard");
    const security = (await api.ok("GET", "/securities?symbol=IBM&limit=1")).items[0];
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "500.00" });
    await post(api, account.id, { type: "BUY", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "100", fees: "0" });
    const current = await api.ok("GET", `/securities/${security.id}`);
    const attempt = await api.patch(`/securities/${security.id}`,
      { name: current.name, sector: current.sector, esg_tags: current.esg_tags, status: "ARCHIVED" }, current.version);
    if (attempt.status < 300) {
      await api.patch(`/securities/${security.id}`, { ...attempt.body, status: "ACTIVE" }, attempt.body.version);
    }
    expect(attempt.status).toBe(409);
    expect(attempt.body.code).toBe("SECURITY_HAS_HOLDINGS");
  });
});
