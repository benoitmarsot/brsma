// Author: benoitmarsot

import { expect, panel, qaName, scrollUntil, section, test } from "./fixtures";
import type { Page } from "@playwright/test";

async function editHousehold(page: Page, name: string) {
  await section(page, "Accounts").click();
  await section(page, "Households").click();
  const edit = page.getByRole("button", { name: `Edit ${name}`, exact: true });
  await scrollUntil(panel(page, "Households"), edit);
  await edit.click();
  await expect(panel(page, "Edit household")).toBeVisible();
}

test.describe("Households", () => {
  test("TC-HH-01 create a household from the UI", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const name = qaName("Household");
    await section(page, "Households").click();
    const form = panel(page, "Create household");
    await form.getByLabel("Household name", { exact: true }).fill(name);
    await form.getByRole("button", { name: "Create household" }).click();
    await expect(page.getByRole("status").filter({ hasText: `${name} saved.` })).toBeVisible();
    expect(await api.find("/households", (h) => h.name === name)).toMatchObject({ status: "ACTIVE" });
  });

  test("TC-HH-02 rename a household and bump its version", async ({ benoit: { page, api } }) => {
    const created = await api.ok("POST", "/households", { name: qaName("Household") });
    await editHousehold(page, created.name);
    const renamed = `${created.name} renamed`;
    await panel(page, "Edit household").getByLabel("Household name", { exact: true }).fill(renamed);
    await page.getByRole("button", { name: "Save household" }).click();
    await expect(page.getByRole("status").filter({ hasText: `${renamed} saved.` })).toBeVisible();
    const after = await api.ok("GET", `/households/${created.id}`);
    expect(after.name).toBe(renamed);
    expect(after.version).toBe(created.version + 1);
  });

  test("TC-HH-03 a household linked to an active account cannot be archived", async ({ benoit: { page, api } }) => {
    const household = await api.ok("POST", "/households", { name: qaName("Linked household") });
    await api.ok("POST", "/accounts", { name: qaName("Linked account"), tax_status: "TAXABLE", household_id: household.id, external_reference: null });
    await editHousehold(page, household.name);
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Archive household", exact: true }).click();
    await expect(panel(page, "Edit household").getByRole("alert")).toBeVisible();
    expect((await api.ok("GET", `/households/${household.id}`)).status).toBe("ACTIVE");
  });

  test("TC-HH-04 an unlinked household can be archived", async ({ benoit: { page, api } }) => {
    const household = await api.ok("POST", "/households", { name: qaName("Archive household") });
    await editHousehold(page, household.name);
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Archive household", exact: true }).click();
    await expect(page.getByRole("status").filter({ hasText: `${household.name} archived.` })).toBeVisible();
    expect((await api.ok("GET", `/households/${household.id}`)).status).toBe("ARCHIVED");
  });
});
