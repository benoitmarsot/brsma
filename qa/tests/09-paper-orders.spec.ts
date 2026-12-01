// Author: benoitmarsot

import { assign, createAccount, dec, expect, panel, post, publishedModel, scrollUntil, section, test } from "./fixtures";
import type { Api } from "./fixtures";
import type { Page } from "@playwright/test";

const ibm = async (api: Api) => (await api.ok("GET", "/securities?symbol=IBM&limit=1")).items[0];

/** IRA with 900 USD settled cash and 1 IBM share pinned 50/50, so a preview proposes an IBM buy. */
async function proposal(api: Api, label: string, flow?: string) {
  const security = await ibm(api);
  const { account, sleeve } = await createAccount(api, label);
  await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "1000.00" });
  await post(api, account.id, { type: "BUY", sleeve_id: sleeve.id, security_id: security.id, quantity: "1", unit_price: "100", fees: "0" });
  const { version } = await publishedModel(api, security.id, "0.5");
  await assign(api, account.id, sleeve.id, version.id);
  const { results } = await api.ok("POST", "/rebalance/preview",
    { account_ids: [account.id], lot_method: "FIFO", net_cash_flows: flow ? { [account.id]: flow } : {} });
  return { account, security, proposal: results[0].proposal };
}

async function reviewBatch(page: Page, batchId: string) {
  await section(page, "Orders").click();
  const list = panel(page, "Batches");
  const row = list.locator("tbody tr").filter({ hasText: batchId });
  await scrollUntil(list, row);
  await row.getByRole("button", { name: "Review batch" }).click();
  return panel(page, "Paper batch details");
}

async function act(page: Page, label: string, expectedStatus: string) {
  const details = panel(page, "Paper batch details");
  await details.getByRole("button", { name: label }).click();
  await details.getByRole("button", { name: "Confirm paper action" }).click();
  await expect(panel(page, "Paper orders").getByRole("status")).toHaveText(expectedStatus);
  await expect(details).toContainText(`Status${expectedStatus}`);
}

test.describe.serial("Paper order lifecycle (two-person control)", () => {
  let batchId = "";
  let accountId = "";
  let securityId = "";

  test("TC-ORD-01 requester asks for approval from a saved proposal", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const created = await proposal(api, "Orders");
    accountId = created.account.id;
    securityId = created.security.id;
    await section(page, "Rebalance").click();
    const saved = panel(page, "Saved proposals");
    await saved.getByLabel("Proposal UUID", { exact: true }).fill(created.proposal.id);
    await saved.getByRole("button", { name: "Open proposal" }).click();
    await panel(page, "Saved rebalance proposal").getByRole("button", { name: "Review for paper approval" }).click();
    const orders = panel(page, "Paper orders");
    await expect(orders.getByLabel("Saved proposal IDs", { exact: true })).toHaveValue(created.proposal.id);
    await orders.getByRole("button", { name: "Request independent approval" }).click();
    await expect(orders.getByRole("status")).toHaveText("Approval requested. A different user must approve these trades.");
    const details = panel(page, "Paper batch details");
    await expect(details).toContainText("StatusAwaiting independent approval");
    await expect(details).toContainText("BUY IBM");
    batchId = (await api.ok("GET", "/orders?limit=200")).items.find((b: any) => b.proposal_ids.includes(created.proposal.id)).id;
    const again = await api.post("/orders/approvals", { proposal_ids: [created.proposal.id] });
    expect(again.status).toBe(409);
    expect(again.body.code).toBe("ORDER_APPROVAL_ALREADY_OPEN");
  });

  test("TC-ORD-02 the requester cannot approve their own batch", async ({ benoit: { api } }) => {
    const self = await api.post(`/orders/${batchId}/actions`, { action: "APPROVE" });
    expect(self.status).toBe(403);
    expect(self.body.code).toBe("SEPARATE_APPROVER_REQUIRED");
  });

  test("TC-ORD-03 a second user approves the batch from the UI", { tag: "@smoke" }, async ({ piotr: { page } }) => {
    await reviewBatch(page, batchId);
    await act(page, "Approve trades", "Approved");
  });

  test("TC-ORD-04 only the requester can submit; the approver cannot acknowledge", async ({ benoit, piotr }) => {
    const batch = await benoit.api.ok("GET", `/orders/${batchId}`);
    const byApprover = await piotr.api.post("/orders/batch", { proposal_ids: batch.proposal_ids });
    expect(byApprover.status).toBe(409);
    expect(byApprover.body.code).toBe("APPROVED_BATCH_REQUIRED");
    await reviewBatch(benoit.page, batchId);
    await act(benoit.page, "Submit to local queue", "Queued for local acknowledgement");
    const ack = await piotr.api.post(`/orders/${batchId}/actions`, { action: "ACKNOWLEDGE" });
    expect(ack.status).toBe(403);
    expect(ack.body.code).toBe("SEPARATE_TRADER_REQUIRED");
    await act(benoit.page, "Acknowledge in simulator", "Acknowledged");
  });

  test("TC-ORD-05 partial simulated fill posts to the ledger and reconciles", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const batch = await api.ok("GET", `/orders/${batchId}`);
    const block = batch.blocks[0];
    const worse = await api.post(`/orders/${batchId}/fills`, { id: crypto.randomUUID(), block_id: block.id, quantity: "0.5", unit_price: String(Number(block.limit_price) + 1), fees: "0" });
    expect(worse.status).toBe(422);
    expect(worse.body.code).toBe("FILL_EXCEEDS_LIMIT");
    const before = await api.ok("GET", `/accounts/${accountId}/holdings`);
    await reviewBatch(page, batchId);
    const fill = panel(page, "Record a simulated fill");
    await fill.getByLabel("Unfilled order block", { exact: true }).selectOption(block.id);
    await fill.getByLabel("Fill quantity", { exact: true }).fill("0.5");
    await fill.getByLabel("Fill unit price (USD)", { exact: true }).fill(block.limit_price);
    await fill.getByLabel("Total fill fees (USD)", { exact: true }).fill("0.25");
    await fill.getByLabel("Confirm paper ledger posting", { exact: true }).check();
    await fill.getByRole("button", { name: "Post simulated fill" }).click();
    await expect(panel(page, "Paper orders").getByRole("status")).toHaveText("Simulated fill posted and reconciled.");
    await expect(panel(page, "Paper batch details")).toContainText("StatusPartially filled");
    await expect(panel(page, "Fills and reconciliation").getByRole("status").filter({ hasText: "matched to ledger postings" }))
      .toHaveText("1 fill(s) matched to ledger postings.");
    const recon = await api.ok("GET", `/orders/${batchId}/reconciliation`);
    expect(recon).toMatchObject({ status: "RECONCILED", fill_count: 1, mismatched_fill_ids: [] });
    const after = await api.ok("GET", `/accounts/${accountId}/holdings`);
    const position = after.items.find((h: any) => h.security_id === securityId);
    expect(dec(position.quantity)).toBe(dec("1.5"));
    expect(after.ledger_version).toBeGreaterThan(before.ledger_version);
  });

  test("TC-ORD-06 cancel the remaining unfilled quantity", async ({ benoit: { page, api } }) => {
    await reviewBatch(page, batchId);
    await act(page, "Cancel remaining orders", "Cancelled");
    const again = await api.post(`/orders/${batchId}/actions`, { action: "CANCEL" });
    expect(again.status).toBe(409);
    expect(again.body.code).toBe("INVALID_ORDER_STATE");
  });
});

test.describe("Paper order rejection and eligibility", () => {
  test("TC-ORD-07 the approver rejects a batch; it can no longer be approved", async ({ benoit, piotr }) => {
    const { proposal: p } = await proposal(benoit.api, "Reject");
    const batch = await benoit.api.ok("POST", "/orders/approvals", { proposal_ids: [p.id] });
    await reviewBatch(piotr.page, batch.id);
    await act(piotr.page, "Reject batch", "Rejected");
    const late = await piotr.api.post(`/orders/${batch.id}/actions`, { action: "APPROVE" });
    expect(late.status).toBe(409);
    expect(late.body.code).toBe("INVALID_ORDER_STATE");
  });

  test("TC-ORD-08 proposals with a simulated cash flow are not eligible for paper orders", async ({ benoit: { api } }) => {
    const { proposal: p } = await proposal(api, "Flow order", "100.00");
    const result = await api.post("/orders/approvals", { proposal_ids: [p.id] });
    expect(result.status).toBe(422);
    expect(result.body.code).toBe("ORDER_PROPOSAL_INELIGIBLE");
  });
});
