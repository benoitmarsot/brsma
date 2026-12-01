// Author: benoitmarsot

import { accountTab, createAccount, expect, openAccount, panel, section, test } from "./fixtures";

test.describe("Workspace navigation", () => {
  test("TC-NAV-01 every workspace section opens its main panel", { tag: "@smoke" }, async ({ benoit: { page } }) => {
    const expected: [string, string][] = [
      ["Households", "Households"], ["Securities", "Securities catalog"], ["Models", "Target models"],
      ["Rebalance", "Rebalance preview"], ["Orders", "Paper orders"], ["Accounts", "Accounts"],
    ];
    for (const [name, heading] of expected) {
      await section(page, name).click();
      await expect(section(page, name)).toHaveAttribute("aria-pressed", "true");
      await expect(panel(page, heading)).toBeVisible();
    }
  });

  test("TC-NAV-02 account workspace exposes all eight account tabs", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const { account } = await createAccount(api, "Nav");
    await openAccount(page, account.name);
    const tabs: [string, string][] = [
      ["Sleeves", "Sleeves"], ["Transactions", "Transactions"], ["Holdings", "Holdings"], ["Tax lots", "Tax lots"],
      ["Audit", "Audit history"], ["Assignments", "Sleeve model assignments"], ["Restrictions", "Buy restrictions"],
      ["Drift", "Valuation and drift"],
    ];
    for (const [name, heading] of tabs) {
      await accountTab(page, name).click();
      await expect(accountTab(page, name)).toHaveAttribute("aria-pressed", "true");
      await expect(panel(page, heading)).toBeVisible();
    }
    await page.getByRole("button", { name: "Back to accounts" }).click();
    await expect(panel(page, "Create account")).toBeVisible();
  });

  test("TC-NAV-03 assistant panel is present beside the workspace", async ({ benoit: { page } }) => {
    const assistant = page.getByRole("complementary", { name: "Assistant" });
    await expect(assistant).toBeVisible();
    await expect(assistant.getByRole("button", { name: "New discussion" })).toBeVisible();
    await expect(assistant.getByRole("heading", { name: "Portfolio assistant" })).toBeVisible();
  });
});
