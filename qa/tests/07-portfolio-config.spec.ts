// Author: benoitmarsot

import { accountTab, createAccount, expect, openAccount, panel, publishedModel, assign, qaName, section, test } from "./fixtures";
import type { Api } from "./fixtures";
import type { Locator } from "@playwright/test";

const ibm = async (api: Api) => (await api.ok("GET", "/securities?symbol=IBM&limit=1")).items[0];

/** Waits for an async-loaded <option> before selecting it. */
async function choose(select: Locator, value: string) {
  // Pickers fetch further pages only while their scroll marker (just above the select) is on screen.
  await expect(async () => {
    await select.scrollIntoViewIfNeeded();
    await expect(select.locator(`option[value="${value}"]`)).toHaveCount(1, { timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  await select.selectOption(value);
}

test.describe("Target models", () => {
  test("TC-MOD-01 create a model, save a draft and publish it from the UI", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const security = await ibm(api);
    const name = qaName("UI model");
    await section(page, "Models").click();
    const create = panel(page, "Create model");
    await create.getByLabel("Model name", { exact: true }).fill(name);
    await create.getByLabel("Description", { exact: true }).fill("Created by Playwright QA");
    await create.getByRole("button", { name: "Create model" }).click();
    await expect(page.getByRole("status").filter({ hasText: `${name} saved.` })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name })).toBeVisible();

    await panel(page, "Model versions").getByRole("button", { name: "New draft" }).click();
    const draft = panel(page, "New model version");
    await choose(draft.getByLabel("Registered security", { exact: true }), security.id);
    await draft.getByRole("button", { name: "Add security allocation" }).click();
    const cashRow = draft.locator("fieldset.subpanel").filter({ has: page.locator("legend", { hasText: /^Cash$/ }) });
    const securityRow = draft.locator("fieldset.subpanel").filter({ has: page.locator("legend", { hasText: "IBM" }) });
    await cashRow.getByLabel("Target weight", { exact: true }).fill("0.4");
    await cashRow.getByLabel("Tolerance", { exact: true }).fill("0.05");
    await securityRow.getByLabel("Target weight", { exact: true }).fill("0.6");
    await securityRow.getByLabel("Tolerance", { exact: true }).fill("0.05");
    await draft.getByRole("button", { name: "Save draft" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Version 1 saved as draft." })).toBeVisible();

    const edit = panel(page, "Edit draft v1");
    await edit.getByRole("button", { name: "Publish draft" }).click();
    await edit.getByRole("button", { name: "Confirm publication" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Version 1 published." })).toBeVisible();
    await expect(panel(page, "Version 1 allocations")).toContainText("0.60");

    const model = await api.find("/models", (m: any) => m.name === name);
    const versions = (await api.ok("GET", `/models/${model.id}/versions`)).items;
    expect(versions).toHaveLength(1);
    expect(versions[0].state).toBe("PUBLISHED");
  });

  test("TC-MOD-02 publishing weights that do not total 1 is rejected", async ({ benoit: { api } }) => {
    const security = await ibm(api);
    const model = await api.ok("POST", "/models", { name: qaName("Bad weights"), description: null });
    const draft = await api.ok("POST", `/models/${model.id}/versions`, { allocations: [
      { asset_type: "CASH", security_id: null, target_weight: "0.3", tolerance: "0" },
      { asset_type: "SECURITY", security_id: security.id, target_weight: "0.6", tolerance: "0" },
    ] });
    const result = await api.post(`/models/${model.id}/versions/${draft.id}/publish`, {});
    expect(result.status).toBe(422);
    expect(result.body.code).toBe("INVALID_ALLOCATIONS");
    const noCash = await api.ok("POST", `/models/${model.id}/versions`, { allocations: [
      { asset_type: "SECURITY", security_id: security.id, target_weight: "1", tolerance: "0" },
    ] });
    expect((await api.post(`/models/${model.id}/versions/${noCash.id}/publish`, {})).body.code).toBe("INVALID_ALLOCATIONS");
  });

  test("TC-MOD-03 published versions are immutable", async ({ benoit: { api } }) => {
    const { model, version } = await publishedModel(api, (await ibm(api)).id);
    const patch = await api.patch(`/models/${model.id}/versions/${version.id}`, { allocations: [
      { asset_type: "CASH", security_id: null, target_weight: "1", tolerance: "0" },
    ] }, version.version);
    expect(patch.status).toBe(409);
    expect(patch.body.code).toBe("MODEL_VERSION_PUBLISHED");
  });

  test("TC-MOD-04 archive a model from the UI; archived models reject new drafts", async ({ benoit: { page, api } }) => {
    const model = await api.ok("POST", "/models", { name: qaName("Archive model"), description: null });
    await section(page, "Models").click();
    const list = panel(page, "Target models");
    const open = list.getByRole("button", { name: `Open ${model.name}`, exact: true });
    for (let i = 0; i < 40 && !(await open.count()); i++) {
      await list.locator(".scroll-marker").scrollIntoViewIfNeeded().catch(() => undefined);
      await page.waitForTimeout(300);
    }
    await open.click();
    const edit = panel(page, "Edit model");
    await edit.getByLabel("Status", { exact: true }).selectOption("ARCHIVED");
    await edit.getByRole("button", { name: "Save model" }).click();
    await expect(page.getByRole("status").filter({ hasText: `${model.name} saved.` })).toBeVisible();
    await expect(panel(page, model.name)).toContainText("ARCHIVED");
    await expect(panel(page, "Model versions").getByRole("button", { name: "New draft" })).toHaveCount(0);
    const draft = await api.post(`/models/${model.id}/versions`, { allocations: [
      { asset_type: "CASH", security_id: null, target_weight: "1", tolerance: "0" },
    ] });
    expect(draft.status).toBe(409);
    expect(draft.body.code).toBe("MODEL_ARCHIVED");
  });
});

test.describe("Model assignments", () => {
  test("TC-ASG-01 pin a published version to a sleeve from the UI; reassigning supersedes it", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const security = await ibm(api);
    const { account, sleeve } = await createAccount(api, "Assign");
    const first = await publishedModel(api, security.id, "0.5");
    await assign(api, account.id, sleeve.id, first.version.id);
    const second = await publishedModel(api, security.id, "0.7");
    await openAccount(page, account.name);
    await accountTab(page, "Assignments").click();
    await page.getByLabel("Sleeve", { exact: true }).selectOption(sleeve.id);
    const form = panel(page, "Pin a published version");
    await choose(form.getByLabel("Model", { exact: true }), second.model.id);
    await choose(form.getByLabel("Published version", { exact: true }), second.version.id);
    await form.getByLabel("Minimum cash (USD)", { exact: true }).fill("25");
    await form.getByLabel("Minimum cash weight", { exact: true }).fill("0.02");
    await form.getByRole("button", { name: "Assign model" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Model assigned. No trades were placed." })).toBeVisible();
    const rows = panel(page, "Sleeve model assignments").locator("tbody tr");
    await expect(rows).toHaveCount(2);
    await expect(rows.filter({ hasText: "Current" })).toHaveCount(1);
    await expect(rows.filter({ hasText: "Superseded" })).toHaveCount(1);
    await expect(rows.filter({ hasText: "Current" })).toContainText("25.00");
  });

  test("TC-ASG-02 draft versions cannot be assigned", async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "Assign draft");
    const model = await api.ok("POST", "/models", { name: qaName("Draft only"), description: null });
    const draft = await api.ok("POST", `/models/${model.id}/versions`, { allocations: [
      { asset_type: "CASH", security_id: null, target_weight: "1", tolerance: "0" },
    ] });
    const result = await api.post(`/accounts/${account.id}/sleeves/${sleeve.id}/model-assignments`,
      { model_version_id: draft.id, minimum_cash_amount: "0", minimum_cash_weight: "0" });
    expect(result.status).toBe(404);
    expect(result.body.code).toBe("PUBLISHED_MODEL_VERSION_NOT_FOUND");
  });
});

test.describe("Buy restrictions", () => {
  test("TC-RST-01 add a sector restriction, then deactivate it from the UI", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Restrict");
    await openAccount(page, account.name);
    await accountTab(page, "Restrictions").click();
    let form = panel(page, "Add restriction");
    await form.getByLabel("Restriction type", { exact: true }).selectOption("SECTOR");
    await form.getByLabel("Restriction code", { exact: true }).fill("Energy");
    await form.getByLabel("Reason", { exact: true }).fill("QA client exclusion");
    await form.getByRole("button", { name: "Save restriction" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Restriction saved." })).toBeVisible();
    const row = panel(page, "Buy restrictions").locator("tbody tr").filter({ hasText: "SECTOR" });
    await expect(row).toContainText("ACTIVE");
    await row.getByRole("button", { name: "Edit" }).click();
    form = panel(page, "Edit restriction");
    await form.getByLabel("Status", { exact: true }).selectOption("INACTIVE");
    await form.getByRole("button", { name: "Save restriction" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Restriction saved." })).toBeVisible();
    await expect(panel(page, "Buy restrictions").locator("tbody tr").filter({ hasText: "SECTOR" })).toContainText("INACTIVE");
    const stored = (await api.ok("GET", `/accounts/${account.id}/restrictions`)).items;
    expect(stored).toHaveLength(1);
    expect(stored[0].status).toBe("INACTIVE");
  });

  test("TC-RST-02 security restriction requires a registered security", async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Restrict sec");
    const missing = await api.post(`/accounts/${account.id}/restrictions`, { type: "SECURITY", value: "00000000-0000-4000-8000-000000000000", reason: null });
    expect(missing.status).toBe(404);
    expect(missing.body.code).toBe("SECURITY_NOT_FOUND");
    const security = await ibm(api);
    await openAccount(page, account.name);
    await accountTab(page, "Restrictions").click();
    const form = panel(page, "Add restriction");
    await expect(form.getByRole("button", { name: "Save restriction" })).toBeDisabled();
    await choose(form.getByLabel("Registered security", { exact: true }), security.id);
    await form.getByRole("button", { name: "Save restriction" }).click();
    await expect(panel(page, "Buy restrictions").locator("tbody tr").filter({ hasText: "SECURITY" })).toContainText("IBM");
  });
});
