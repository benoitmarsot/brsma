// Author: benoitmarsot

import { RUN_ID, expect, test } from "./fixtures";
import type { Page } from "@playwright/test";

const assistant = (page: Page) => page.getByRole("complementary", { name: "Assistant" });

async function showDiscussions(page: Page) {
  const lists = assistant(page).getByRole("group", { name: "Discussion lists" });
  if (!(await lists.isVisible())) await assistant(page).getByRole("button", { name: "Go to discussions" }).click();
  await expect(lists).toBeVisible();
}

async function newDiscussion(page: Page, modelLabel?: string) {
  const panel = assistant(page);
  await panel.getByRole("button", { name: "New discussion" }).click();
  const composer = panel.getByRole("textbox", { name: "Message" });
  await expect(composer).toBeVisible();
  const model = panel.getByRole("combobox", { name: "Model" });
  await expect(panel.getByText("Loading models...")).toHaveCount(0, { timeout: 20_000 });
  if (modelLabel) await model.selectOption({ label: modelLabel });
  else await model.selectOption("");
  return composer;
}

test.describe("Portfolio assistant", () => {
  test("TC-AI-01 save a message without a model, star it, find it under Starred, then delete it", { tag: "@smoke" }, async ({ benoit: { page, api } }) => {
    const text = `QA ${RUN_ID} saved note ${Date.now()}`;
    const composer = await newDiscussion(page);
    await composer.click();
    await page.keyboard.insertText(text);
    await assistant(page).getByRole("button", { name: "Save message" }).click();
    const transcript = assistant(page).getByRole("region", { name: "Discussion messages" });
    await expect(transcript.locator('li[data-message-role="user"]').filter({ hasText: text })).toBeVisible();
    await expect(transcript.locator('li[data-message-role="assistant"]')).toHaveCount(0);

    const discussion = (await api.ok("GET", "/ai/discussions?limit=50")).items.find((d: any) => d.title === text);
    expect(discussion).toBeTruthy();
    const star = assistant(page).getByRole("button", { name: "Star discussion" });
    await star.click();
    await expect(star).toHaveAttribute("aria-pressed", "true");
    expect((await api.ok("GET", "/ai/discussions?favorites_only=true&limit=50")).items.map((d: any) => d.id)).toContain(discussion.id);

    await showDiscussions(page);
    await assistant(page).getByRole("button", { name: "Starred discussions" }).click();
    await expect(assistant(page).getByRole("button", { name: `Starred: ${text}` })).toBeVisible();
    await assistant(page).getByRole("button", { name: `Delete ${text}` }).click();
    await expect(assistant(page).getByRole("button", { name: `Starred: ${text}` })).toHaveCount(0);
    expect((await api.get(`/ai/discussions/${discussion.id}/messages`)).status).toBe(404);
  });

  test("TC-AI-02 configured models are offered in the model selector", async ({ benoit: { page, api } }) => {
    const models = (await api.ok("GET", "/ai/discussions/models")) as any[];
    expect(models.length).toBeGreaterThan(0);
    await newDiscussion(page);
    const options = assistant(page).getByRole("combobox", { name: "Model" }).locator("option");
    await expect(options.first()).toHaveText("Save only (no model)");
    expect(await options.count()).toBeGreaterThan(1);
  });

  test("TC-AI-03 messages over 4,000 characters are blocked in the UI and the API", async ({ benoit: { page, api } }) => {
    const composer = await newDiscussion(page);
    await composer.click();
    await page.keyboard.insertText("x".repeat(4001));
    await expect(assistant(page).getByRole("alert").filter({ hasText: "Messages must be 4,000 characters or fewer." })).toBeVisible();
    await expect(assistant(page).getByRole("button", { name: "Save message" })).toBeDisabled();
    const discussion = await api.ok("POST", "/ai/discussions", {});
    const tooLong = await api.post(`/ai/discussions/${discussion.id}/messages`, { content: "x".repeat(4001) });
    expect(tooLong.status).toBe(422);
    const ok = await api.post(`/ai/discussions/${discussion.id}/messages`, { content: "x".repeat(4000) });
    expect(ok.status).toBe(201);
    await api.call("DELETE", `/ai/discussions/${discussion.id}`);
  });

  test("TC-AI-04 discussions are private to their owner", async ({ benoit, piotr }) => {
    const discussion = await benoit.api.ok("POST", "/ai/discussions", {});
    await benoit.api.ok("POST", `/ai/discussions/${discussion.id}/messages`, { content: `QA ${RUN_ID} private` });
    expect((await piotr.api.get(`/ai/discussions/${discussion.id}/messages`)).status).toBe(404);
    expect((await piotr.api.call("DELETE", `/ai/discussions/${discussion.id}`)).status).toBe(404);
    const theirs = (await piotr.api.ok("GET", "/ai/discussions?limit=50")).items.map((d: any) => d.id);
    expect(theirs).not.toContain(discussion.id);
    expect((await benoit.api.call("DELETE", `/ai/discussions/${discussion.id}`)).status).toBe(200);
  });

  test("TC-AI-05 live model answers a read-only portfolio question", async ({ benoit: { page } }) => {
    test.skip(process.env.QA_LIVE_AI !== "1", "Set QA_LIVE_AI=1 to call a real model provider (costs tokens, non-deterministic).");
    test.setTimeout(180_000);
    const panel = assistant(page);
    await panel.getByRole("button", { name: "New discussion" }).click();
    const model = panel.getByRole("combobox", { name: "Model" });
    await expect(model.locator("option").nth(1)).toBeAttached({ timeout: 20_000 });
    await model.selectOption({ index: 1 });
    await panel.getByRole("textbox", { name: "Message" }).click();
    await page.keyboard.insertText("How many accounts do I have? Answer in one short sentence.");
    await panel.getByRole("button", { name: "Send" }).click();
    await expect(panel.locator('li[data-message-role="assistant"]').last()).toContainText(/\w+/, { timeout: 150_000 });
  });
});
