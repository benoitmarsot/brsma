// Author: benoitmarsot

import { accountTab, assign, createAccount, dec, expect, mul, openAccount, panel, post, publishedModel, section, test } from "./fixtures";
import type { Api } from "./fixtures";
import type { Locator } from "@playwright/test";

const ibm = async (api: Api) => (await api.ok("GET", "/securities?symbol=IBM&limit=1")).items[0];

async function choose(select: Locator, value: string) {
  // Pickers fetch further pages only while their scroll marker (just above the select) is on screen.
  await expect(async () => {
    await select.scrollIntoViewIfNeeded();
    await expect(select.locator(`option[value="${value}"]`)).toHaveCount(1, { timeout: 1_000 });
  }).toPass({ timeout: 30_000 });
  await select.selectOption(value);
}

/** IRA account with 1000 USD settled cash, 1 IBM share and IBM pinned at a 50% target. */
async function modeledAccount(api: Api, label: string) {
  const security = await ibm(api);
  const { account, sleeve } = await createAccount(api, label);
  await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "1000.00" });
  await post(api, account.id, { type: "BUY", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "100", fees: "0" });
  const { version } = await publishedModel(api, security.id, "0.5");
  await assign(api, account.id, sleeve.id, version.id);
  return { account, sleeve, security };
}

const preview = (api: Api, accountId: string, flow?: string) => api.ok("POST", "/rebalance/preview",
  { account_ids: [accountId], lot_method: "FIFO", net_cash_flows: flow ? { [accountId]: flow } : {} });

test.describe("Valuation and drift", () => {
  test("TC-DRF-01 account NAV equals cash plus market value at the snapshot price", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account, security } = await modeledAccount(api, "Drift");
    const drift = await api.ok("GET", `/accounts/${account.id}/drift`);
    const price = drift.snapshot.prices.find((p: any) => p.security_id === security.id).price;
    const expected = dec("900") + mul(dec(1), dec(price));
    const diff = dec(drift.nav) - expected;
    expect(diff < 0n ? -diff : diff).toBeLessThan(dec("0.01"));
    expect(drift.sleeves[0].status).toBe("CALCULATED");
    const asset = drift.sleeves[0].assets.find((a: any) => a.security_id === security.id);
    expect(dec(asset.master_target_weight)).toBe(dec("0.5"));
    await openAccount(page, account.name);
    await accountTab(page, "Drift").click();
    const view = panel(page, "Valuation and drift");
    await expect(view).toContainText("Account NAV");
    await expect(view).toContainText(drift.nav.replace(/(\.\d{2})\d*$/, "$1"));
    await expect(view.getByRole("heading", { level: 3 })).toHaveCount(1);
    await view.getByRole("button", { name: "Refresh valuation" }).click();
    await expect(view).toContainText("Account NAV");
  });

  test("TC-DRF-02 a sleeve without a pinned model is reported as unassigned", async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "Unassigned");
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "10.00" });
    const drift = await api.ok("GET", `/accounts/${account.id}/drift`);
    expect(drift.sleeves[0].status).toBe("UNASSIGNED_MODEL");
    expect(dec(drift.nav)).toBe(dec("10"));
  });
});

test.describe("Rebalance preview", () => {
  test("TC-RBL-01 preview from the UI proposes a buy and posts nothing", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account } = await modeledAccount(api, "Rebalance");
    const before = await api.ok("GET", `/accounts/${account.id}/holdings`);
    await section(page, "Rebalance").click();
    const form = panel(page, "Rebalance preview");
    await choose(form.getByLabel("Add account", { exact: true }), account.id);
    await expect(form.locator("legend", { hasText: account.name })).toBeVisible();
    await form.getByLabel("Sell lot method", { exact: true }).selectOption("FIFO");
    await form.getByRole("button", { name: "Run preview" }).click();
    const results = panel(page, "Batch results");
    await expect(results).toContainText("Succeeded");
    await results.getByRole("button", { name: "View proposal" }).click();
    const proposal = panel(page, "Saved rebalance proposal");
    await expect(proposal.locator("tbody tr").filter({ hasText: "Buy" })).toContainText("IBM");
    await expect(proposal).toContainText("Tax budget, Wash sale");
    const after = await api.ok("GET", `/accounts/${account.id}/holdings`);
    expect(after.ledger_version).toBe(before.ledger_version);
    expect(after.cash_balance).toBe(before.cash_balance);
  });

  test("TC-RBL-02 a simulated cash flow is not posted and requires a fresh proposal", async ({ benoit: { page, api } }) => {
    const { account } = await modeledAccount(api, "Cash flow");
    const result = (await preview(api, account.id, "500.00")).results[0];
    expect(result.status).toBe("SUCCEEDED");
    expect(result.proposal.requires_posted_flow_and_fresh_preview).toBe(true);
    expect(dec(result.proposal.sleeves[0].cash_flow)).toBe(dec("500"));
    expect(dec((await api.ok("GET", `/accounts/${account.id}/holdings`)).cash_balance)).toBe(dec("900"));
    await section(page, "Rebalance").click();
    const saved = panel(page, "Saved proposals");
    await saved.getByLabel("Proposal UUID", { exact: true }).fill(result.proposal.id);
    await saved.getByRole("button", { name: "Open proposal" }).click();
    const view = panel(page, "Saved rebalance proposal");
    await expect(view).toContainText(result.proposal.id);
    await expect(view).toContainText("The cash flow was not posted");
    await expect(view.getByRole("button", { name: "Review for paper approval" })).toHaveCount(0);
  });

  test("TC-RBL-03 proposals are private to their creator", async ({ benoit, piotr }) => {
    const { account } = await modeledAccount(benoit.api, "Private");
    const id = (await preview(benoit.api, account.id)).results[0].proposal.id;
    expect((await benoit.api.get(`/rebalance/proposals/${id}`)).status).toBe(200);
    const other = await piotr.api.get(`/rebalance/proposals/${id}`);
    expect(other.status).toBe(404);
    expect(other.body.code).toBe("PROPOSAL_NOT_FOUND");
  });

  test("TC-RBL-04 an active security restriction blocks the model buy", async ({ benoit: { api } }) => {
    const { account, security } = await modeledAccount(api, "Restricted");
    await api.ok("POST", `/accounts/${account.id}/restrictions`, { type: "SECURITY", value: security.id, reason: "QA restricted" });
    const proposal = (await preview(api, account.id)).results[0].proposal;
    const buys = proposal.sleeves.flatMap((s: any) => s.orders).filter((o: any) => o.side === "BUY" && o.security_id === security.id);
    expect(buys).toHaveLength(0);
    expect(proposal.current.active_restrictions).toHaveLength(1);
  });

  test("TC-RBL-05 an unknown account fails independently while the rest of the batch succeeds", async ({ benoit: { api } }) => {
    const { account } = await modeledAccount(api, "Batch ok");
    const unknown = "00000000-0000-4000-8000-000000000000";
    const { results } = await api.ok("POST", "/rebalance/preview", { account_ids: [account.id, unknown], lot_method: "HIFO", net_cash_flows: {} });
    const byId = Object.fromEntries(results.map((r: any) => [r.account_id, r]));
    expect(byId[account.id].status).toBe("SUCCEEDED");
    expect(byId[unknown]).toMatchObject({ status: "FAILED", http_status: 404, code: "ACCOUNT_NOT_FOUND" });
  });
});
