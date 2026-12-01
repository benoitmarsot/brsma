// Author: benoitmarsot

import { accountTab, createAccount, dec, expect, isoDate, mul, openAccount, panel, post, test } from "./fixtures";
import type { Api } from "./fixtures";
import type { Page } from "@playwright/test";

const cash = async (api: Api, accountId: string) => dec((await api.ok("GET", `/accounts/${accountId}/holdings`)).cash_balance);
const ibm = async (api: Api) => (await api.ok("GET", "/securities?symbol=IBM&limit=1")).items[0];

async function postForm(page: Page, type: string) {
  await accountTab(page, "Transactions").click();
  const form = panel(page, "Post a transaction");
  await form.getByLabel("Event type", { exact: true }).selectOption(type);
  await form.getByLabel("Sleeve", { exact: true }).selectOption({ index: 1 });
  return form;
}

/** Account with three IBM lots at distinct dates and bases: A(100), B(120), C(110). */
async function threeLots(api: Api, tax: "TAXABLE" | "IRA" = "TAXABLE") {
  const { account, sleeve } = await createAccount(api, "Lots", tax);
  const security = await ibm(api);
  await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "1000.00", trade_date: isoDate(10) });
  const lots: string[] = [];
  for (const [days, price] of [[9, "100"], [8, "120"], [7, "110"]] as const) {
    const buy = await post(api, account.id, { type: "BUY", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: price, fees: "0", trade_date: isoDate(days) });
    lots.push(buy.created_lot_ids[0]);
  }
  return { account, sleeve, security, lots };
}

test.describe("Ledger: cash events", () => {
  test("TC-LED-01 post a deposit from the UI and see it in holdings", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Deposit");
    await openAccount(page, account.name);
    const form = await postForm(page, "DEPOSIT");
    await form.getByLabel("Amount (USD)", { exact: true }).fill("1000.00");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(page.getByRole("status").filter({ hasText: `DEPOSIT · ${isoDate()} posted.` })).toBeVisible();
    await expect(panel(page, "Transaction details")).toContainText("1000.00");
    await accountTab(page, "Holdings").click();
    await expect(panel(page, "Holdings")).toContainText("1000.00 USD");
    expect(await cash(api, account.id)).toBe(dec("1000"));
  });

  test("TC-LED-02 a withdrawal larger than cash is rejected; a valid one reduces cash", async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Withdraw");
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "100.00" });
    await openAccount(page, account.name);
    let form = await postForm(page, "WITHDRAWAL");
    await form.getByLabel("Amount (USD)", { exact: true }).fill("100.01");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(form.getByRole("alert")).toBeVisible();
    expect(await cash(api, account.id)).toBe(dec("100"));
    form = await postForm(page, "WITHDRAWAL");
    await form.getByLabel("Amount (USD)", { exact: true }).fill("40.25");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(page.getByRole("status").filter({ hasText: "WITHDRAWAL" })).toBeVisible();
    expect(await cash(api, account.id)).toBe(dec("59.75"));
  });

  test("TC-LED-03 a dividend on a held security credits cash", async ({ benoit: { page, api } }) => {
    const { account, security } = await threeLots(api);
    const before = await cash(api, account.id);
    await openAccount(page, account.name);
    const form = await postForm(page, "DIVIDEND");
    await form.getByLabel("Security", { exact: true }).selectOption(security.id);
    await form.getByLabel("Amount (USD)", { exact: true }).fill("3.33");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(page.getByRole("status").filter({ hasText: "DIVIDEND" })).toBeVisible();
    expect(await cash(api, account.id)).toBe(before + dec("3.33"));
  });
});

test.describe("Ledger: trades", () => {
  test("TC-LED-04 buy from the UI uses the Alpaca price and fees in cost basis", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Buy");
    const security = await ibm(api);
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "5000.00" });
    await openAccount(page, account.name);
    const form = await postForm(page, "BUY");
    await form.getByLabel("Security", { exact: true }).selectOption(security.id);
    const price = form.getByLabel("Unit price (USD)", { exact: true });
    await expect(price).toHaveValue(/^\d+(\.\d+)?$/, { timeout: 30_000 });
    await expect(form.getByText(/Alpaca IEX last trade/)).toBeVisible();
    const unitPrice = await price.inputValue();
    await form.getByLabel("Quantity", { exact: true }).fill("2");
    await form.getByLabel("Fees (USD)", { exact: true }).fill("1.50");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(page.getByRole("status").filter({ hasText: "BUY" })).toBeVisible();
    const expectedBasis = mul(dec(2), dec(unitPrice)) + dec("1.50");
    expect(await cash(api, account.id)).toBe(dec("5000") - expectedBasis);
    const holdings = await api.ok("GET", `/accounts/${account.id}/holdings`);
    const position = holdings.items.find((h: any) => h.security_id === security.id);
    expect(dec(position.quantity)).toBe(dec(2));
    expect(dec(position.adjusted_cost_basis)).toBe(expectedBasis);
    await accountTab(page, "Holdings").click();
    await expect(panel(page, "Holdings").locator("tbody tr")).toHaveCount(1);
  });

  test("TC-LED-05 FIFO, LIFO and HIFO each dispose of the correct lot", async ({ benoit: { api } }) => {
    const { account, sleeve, security, lots: [a, b, c] } = await threeLots(api);
    const sell = (lot_method: string) => post(api, account.id, { type: "SELL", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "130", fees: "0", lot_method, trade_date: isoDate(1) });
    const fifo = await sell("FIFO");
    expect(fifo.disposals.map((d: any) => d.tax_lot_id)).toEqual([a]);
    expect(dec(fifo.disposals[0].realized_gain_loss)).toBe(dec("30"));
    expect(fifo.disposals[0].holding_period_class).toBe("SHORT_TERM");
    const lifo = await sell("LIFO");
    expect(lifo.disposals.map((d: any) => d.tax_lot_id)).toEqual([c]);
    const hifo = await post(api, account.id, { type: "SELL", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "100", fees: "1", lot_method: "HIFO", trade_date: isoDate(1) });
    expect(hifo.disposals.map((d: any) => d.tax_lot_id)).toEqual([b]);
    expect(dec(hifo.disposals[0].realized_gain_loss)).toBe(dec("-21"));
    // 1000 deposit - 330 bought + 130 + 130 + (100 - 1 fee) proceeds
    expect(await cash(api, account.id)).toBe(dec("1029"));
  });

  test("TC-LED-06 specific-lot sale from the UI disposes the chosen lot", async ({ benoit: { page, api } }) => {
    const { account, security, lots: [, b] } = await threeLots(api);
    await openAccount(page, account.name);
    const form = await postForm(page, "SELL");
    await form.getByLabel("Security", { exact: true }).selectOption(security.id);
    await form.getByLabel("Quantity", { exact: true }).fill("1");
    await form.getByLabel("Unit price (USD)", { exact: true }).fill("125");
    await form.getByLabel("Lot method", { exact: true }).selectOption("SPECIFIC_ID");
    await form.getByRole("button", { name: "Add lot" }).click();
    await form.getByLabel("Lot 1", { exact: true }).selectOption(b);
    await form.getByLabel("Lot 1 quantity", { exact: true }).fill("1");
    await form.getByRole("button", { name: "Post to ledger" }).click();
    await expect(page.getByRole("status").filter({ hasText: "SELL" })).toBeVisible();
    const lot = await api.ok("GET", `/accounts/${account.id}/tax-lots/${b}`);
    expect(dec(lot.remaining_quantity)).toBe(0n);
    expect(lot.disposals).toHaveLength(1);
    expect(dec(lot.disposals[0].realized_gain_loss)).toBe(dec("5"));
  });

  test("TC-LED-07 selling more units than held is rejected without side effects", async ({ benoit: { api } }) => {
    const { account, sleeve, security } = await threeLots(api);
    const before = await api.ok("GET", `/accounts/${account.id}/holdings`);
    const oversell = await api.post(`/accounts/${account.id}/transactions`, { type: "SELL", sleeve_id: sleeve.id, security_id: security.id, quantity: "3.5", unit_price: "100", fees: "0", lot_method: "FIFO", source: "QA", external_event_id: null, trade_date: isoDate(1) });
    expect(oversell.status).toBeGreaterThanOrEqual(400);
    expect(oversell.status).toBeLessThan(500);
    const after = await api.ok("GET", `/accounts/${account.id}/holdings`);
    expect(after.ledger_version).toBe(before.ledger_version);
    expect(after.cash_balance).toBe(before.cash_balance);
  });

  test("TC-LED-08 IRA disposals are not classified for tax", async ({ benoit: { api } }) => {
    const { account, sleeve, security } = await threeLots(api, "IRA");
    const sale = await post(api, account.id, { type: "SELL", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "130", fees: "0", lot_method: "FIFO", trade_date: isoDate(1) });
    expect(sale.disposals[0].holding_period_class).toBe("UNCLASSIFIED");
  });
});

test.describe("Ledger: corrections and review", () => {
  test("TC-LED-09 reverse the latest transaction from the UI; history is retained", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Reversal");
    const first = await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "100.00" });
    const latest = await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "50.00" });
    const notLatest = await api.post(`/accounts/${account.id}/transactions/${first.id}/reverse`, { reason: "QA out-of-order" });
    expect(notLatest.status).toBe(409);
    await openAccount(page, account.name);
    await accountTab(page, "Transactions").click();
    await panel(page, "Transactions").locator("tbody tr").filter({ hasText: "50.00 USD" }).getByRole("button", { name: "Details" }).click();
    const details = panel(page, "Transaction details");
    await details.getByLabel("Reversal reason", { exact: true }).fill("QA automated correction");
    page.once("dialog", (dialog) => dialog.accept());
    await details.getByRole("button", { name: "Reverse transaction" }).click();
    await expect(page.getByRole("status").filter({ hasText: "REVERSAL" })).toBeVisible();
    expect(await cash(api, account.id)).toBe(dec("100"));
    const all = (await api.ok("GET", `/accounts/${account.id}/transactions`)).items;
    expect(all.map((t: any) => t.type).sort()).toEqual(["DEPOSIT", "DEPOSIT", "REVERSAL"]);
    const reversal = all.find((t: any) => t.type === "REVERSAL");
    expect(reversal.reverses_id).toBe(latest.id);
    const again = await api.post(`/accounts/${account.id}/transactions/${latest.id}/reverse`, { reason: "QA double reversal" });
    expect(again.status).toBe(409);
  });

  test("TC-LED-10 transaction filters narrow the list by event type", async ({ benoit: { page, api } }) => {
    const { account } = await threeLots(api);
    await openAccount(page, account.name);
    await accountTab(page, "Transactions").click();
    const list = panel(page, "Transactions");
    await expect(list.locator("tbody tr")).toHaveCount(4);
    await list.getByText("Filters", { exact: true }).click();
    await list.getByLabel("Event type", { exact: true }).selectOption("BUY");
    await list.getByRole("button", { name: "Apply filters" }).click();
    await expect(list.locator("tbody tr")).toHaveCount(3);
    for (const row of await list.locator("tbody tr").all()) await expect(row).toContainText("BUY");
    await list.getByRole("button", { name: "Clear filters" }).click();
    await expect(list.locator("tbody tr")).toHaveCount(4);
  });

  test("TC-LED-11 tax lots show remaining basis, state filters and lot details", async ({ benoit: { page, api } }) => {
    const { account, sleeve, security } = await threeLots(api);
    await post(api, account.id, { type: "SELL", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "130", fees: "0", lot_method: "FIFO", trade_date: isoDate(1) });
    await openAccount(page, account.name);
    await accountTab(page, "Tax lots").click();
    const lots = panel(page, "Tax lots");
    await expect(lots.locator("tbody tr")).toHaveCount(3);
    await lots.getByText("Filters", { exact: true }).click();
    await lots.getByLabel("Lot state", { exact: true }).selectOption("CLOSED");
    await lots.getByRole("button", { name: "Apply filters" }).click();
    await expect(lots.locator("tbody tr")).toHaveCount(1);
    await lots.locator("tbody tr").first().getByRole("button", { name: "Details" }).click();
    await expect(panel(page, "Lot details")).toBeVisible();
    await expect(panel(page, "Lot details")).toContainText("100.00");
  });

  test("TC-LED-12 audit history records ledger and account changes", async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Audit");
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "20.00" });
    const events = (await api.ok("GET", `/accounts/${account.id}/audit-events`)).items;
    expect(events.length).toBeGreaterThanOrEqual(2);
    expect(events.every((e: any) => e.actor_id && e.request_id && e.account_id === account.id)).toBe(true);
    expect(events.some((e: any) => e.transaction_id)).toBe(true);
    await openAccount(page, account.name);
    await accountTab(page, "Audit").click();
    const audit = panel(page, "Audit history");
    await expect(audit.locator("tbody tr")).toHaveCount(events.length);
    await audit.locator("tbody tr").first().getByRole("button", { name: "Details" }).click();
    await expect(page.getByRole("button", { name: "Close details" })).toBeVisible();
  });
});
