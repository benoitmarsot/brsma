// Author: benoitmarsot

import { accountTab, createAccount, expect, openAccount, panel, post, qaName, section, test } from "./fixtures";

test.describe("Accounts", () => {
  test("TC-ACC-01 create a taxable account with an automatic default sleeve", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const name = qaName("Account");
    await section(page, "Accounts").click();
    const form = panel(page, "Create account");
    await form.getByLabel("Account name", { exact: true }).fill(name);
    await form.getByLabel("Tax status", { exact: true }).selectOption("TAXABLE");
    await form.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("heading", { level: 2, name, exact: true })).toBeVisible();
    const facts = panel(page, name);
    await expect(facts.getByText("TAXABLE", { exact: true })).toBeVisible();
    await expect(facts.getByText("USD", { exact: true })).toBeVisible();
    const sleeves = panel(page, "Sleeves");
    await expect(sleeves.getByRole("row").filter({ hasText: "Yes" })).toHaveCount(1);
    const account = await api.find("/accounts", (a) => a.name === name);
    const listed = await api.ok("GET", `/accounts/${account.id}/sleeves`);
    expect(listed.items.filter((s: any) => s.is_default)).toHaveLength(1);
  });

  test("TC-ACC-02 edit an account name and link it to a household", async ({ benoit: { page, api } }) => {
    const household = await api.ok("POST", "/households", { name: qaName("Account household") });
    const { account } = await createAccount(api, "Editable", "TAXABLE");
    await openAccount(page, account.name);
    await page.getByRole("button", { name: "Edit account" }).click();
    const form = panel(page, "Edit account");
    const renamed = `${account.name} edited`;
    await form.getByLabel("Account name", { exact: true }).fill(renamed);
    await form.getByLabel("Household (optional)", { exact: true }).selectOption({ label: household.name });
    await form.getByRole("button", { name: "Save account" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Account saved." })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: renamed, exact: true })).toBeVisible();
    const after = await api.ok("GET", `/accounts/${account.id}`);
    expect(after).toMatchObject({ name: renamed, household_id: household.id, version: account.version + 1 });
  });

  test("TC-ACC-03 external references are unique within the tenant", async ({ benoit: { api } }) => {
    const reference = `QA-REF-${crypto.randomUUID().slice(0, 8)}`;
    await api.ok("POST", "/accounts", { name: qaName("Ref A"), tax_status: "IRA", household_id: null, external_reference: reference });
    const duplicate = await api.post("/accounts", { name: qaName("Ref B"), tax_status: "IRA", household_id: null, external_reference: reference });
    expect(duplicate.status).toBe(409);
  });

  test("TC-ACC-04 tax status is locked after ledger activity", async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Locked tax", "TAXABLE");
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "10.00" });
    await openAccount(page, account.name);
    await page.getByRole("button", { name: "Edit account" }).click();
    await expect(panel(page, "Edit account").getByLabel("Tax status", { exact: true })).toBeDisabled();
    const current = await api.ok("GET", `/accounts/${account.id}`);
    const change = await api.patch(`/accounts/${account.id}`, { tax_status: "IRA" }, current.version);
    expect(change.status).toBeGreaterThanOrEqual(400);
    expect((await api.ok("GET", `/accounts/${account.id}`)).tax_status).toBe("TAXABLE");
  });

  test("TC-ACC-05 an account holding cash cannot be archived", async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Funded archive");
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "5.00" });
    await openAccount(page, account.name);
    await page.getByRole("button", { name: "Edit account" }).click();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Archive account", exact: true }).click();
    await expect(panel(page, "Edit account").getByRole("alert")).toBeVisible();
    expect((await api.ok("GET", `/accounts/${account.id}`)).status).toBe("ACTIVE");
  });

  test("TC-ACC-06 an empty account can be archived and becomes read-only", async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Empty archive");
    await openAccount(page, account.name);
    await page.getByRole("button", { name: "Edit account" }).click();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Archive account", exact: true }).click();
    await expect(page.getByRole("status").filter({ hasText: "Account archived." })).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit account" })).toHaveCount(0);
    expect((await api.ok("GET", `/accounts/${account.id}`)).status).toBe("ARCHIVED");
  });
});

test.describe("Sleeves", () => {
  test("TC-SLV-01 create an additional sleeve without changing the default", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Sleeves");
    await openAccount(page, account.name);
    const name = qaName("Sleeve");
    await panel(page, "Create sleeve").getByLabel("Sleeve name", { exact: true }).fill(name);
    await page.getByRole("button", { name: "Create sleeve" }).click();
    await expect(page.getByRole("status").filter({ hasText: `${name} saved.` })).toBeVisible();
    await expect(panel(page, "Sleeves").getByRole("row").filter({ hasText: name })).toContainText("No");
    const sleeves = (await api.ok("GET", `/accounts/${account.id}/sleeves`)).items;
    expect(sleeves).toHaveLength(2);
    expect(sleeves.find((s: any) => s.is_default).id).toBe(sleeve.id);
  });

  test("TC-SLV-02 the default sleeve cannot be archived", async ({ benoit: { page, api } }) => {
    const { account, sleeve } = await createAccount(api, "Default sleeve");
    await openAccount(page, account.name);
    await page.getByRole("button", { name: `Edit ${sleeve.name}`, exact: true }).click();
    await expect(page.getByRole("button", { name: "Archive sleeve", exact: true })).toBeDisabled();
    const attempt = await api.patch(`/accounts/${account.id}/sleeves/${sleeve.id}`, { status: "ARCHIVED" }, sleeve.version);
    expect(attempt.status).toBeGreaterThanOrEqual(400);
  });

  test("TC-SLV-03 a nonempty sleeve cannot be archived; an empty one can", async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Archive sleeves");
    const funded = await api.ok("POST", `/accounts/${account.id}/sleeves`, { name: qaName("Funded sleeve") });
    const empty = await api.ok("POST", `/accounts/${account.id}/sleeves`, { name: qaName("Empty sleeve") });
    await post(api, account.id, { type: "DEPOSIT", sleeve_id: funded.id, amount: "1.00" });
    const blocked = await api.patch(`/accounts/${account.id}/sleeves/${funded.id}`, { status: "ARCHIVED" }, funded.version);
    expect(blocked.status).toBe(409);
    await openAccount(page, account.name);
    await accountTab(page, "Sleeves").click();
    await page.getByRole("button", { name: `Edit ${empty.name}`, exact: true }).click();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Archive sleeve", exact: true }).click();
    await expect(page.getByRole("status").filter({ hasText: `${empty.name} archived.` })).toBeVisible();
    await expect(panel(page, "Sleeves").getByRole("row").filter({ hasText: empty.name })).toContainText("ARCHIVED");
  });
});
