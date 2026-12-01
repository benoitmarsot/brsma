// Author: benoitmarsot

import { createAccount, dec, expect, isoDate, test } from "./fixtures";

const UNKNOWN = "00000000-0000-4000-8000-000000000000";

test.describe("API contracts", () => {
  test("TC-API-01 replaying a write with the same Idempotency-Key returns the original result once", { tag: "@smoke" }, async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "Idempotent");
    const body = { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "10.00", source: "QA", external_event_id: null, trade_date: isoDate(1) };
    const key = crypto.randomUUID();
    const first = await api.post(`/accounts/${account.id}/transactions`, body, key);
    const replay = await api.post(`/accounts/${account.id}/transactions`, body, key);
    expect(first.status).toBe(201);
    expect(replay.status).toBeLessThan(300);
    expect(replay.body.id).toBe(first.body.id);
    const holdings = await api.ok("GET", `/accounts/${account.id}/holdings`);
    expect(dec(holdings.cash_balance)).toBe(dec("10"));
    const conflict = await api.post(`/accounts/${account.id}/transactions`, { ...body, amount: "11.00" }, key);
    expect(conflict.status).toBe(409);
    expect(conflict.body.code).toBe("IDEMPOTENCY_CONFLICT");
  });

  test("TC-API-02 ledger writes without an Idempotency-Key are rejected", async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "No key");
    const result = await api.call("POST", `/accounts/${account.id}/transactions`, {
      body: { type: "DEPOSIT", sleeve_id: sleeve.id, amount: "1.00", source: "QA", external_event_id: null, trade_date: isoDate(1) },
    });
    expect(result.status).toBe(422);
    expect((await api.ok("GET", `/accounts/${account.id}/transactions`)).items).toHaveLength(0);
  });

  test("TC-API-03 updates require a current If-Match ETag", async ({ benoit: { api } }) => {
    const { account } = await createAccount(api, "ETag");
    const update = { name: account.name, tax_status: account.tax_status, household_id: null, external_reference: null };
    const missing = await api.call("PATCH", `/accounts/${account.id}`, { body: update });
    expect(missing.status).toBe(428);
    expect(missing.body.code).toBe("PRECONDITION_REQUIRED");
    const stale = await api.patch(`/accounts/${account.id}`, update, account.version + 5);
    expect(stale.status).toBe(412);
    const current = await api.get(`/accounts/${account.id}`);
    expect(current.headers.etag).toBe(`"${account.version}"`);
  });

  test("TC-API-04 malformed money and quantities are rejected", async ({ benoit: { api } }) => {
    const { account, sleeve } = await createAccount(api, "Decimals");
    for (const amount of ["abc", "-5.00", "1e3", "0"]) {
      const result = await api.post(`/accounts/${account.id}/transactions`,
        { type: "DEPOSIT", sleeve_id: sleeve.id, amount, source: "QA", external_event_id: null, trade_date: isoDate(1) });
      expect(result.status, `amount ${amount}`).toBe(422);
    }
    expect((await api.ok("GET", `/accounts/${account.id}/transactions`)).items).toHaveLength(0);
  });

  test("TC-API-05 errors are problem+json with a code and request id", async ({ benoit: { api } }) => {
    const missing = await api.get(`/accounts/${UNKNOWN}`);
    expect(missing.status).toBe(404);
    expect(missing.headers["content-type"]).toContain("application/problem+json");
    expect(missing.body).toMatchObject({ status: 404, code: "ACCOUNT_NOT_FOUND" });
    expect(missing.body.request_id).toMatch(/^[0-9a-f-]{36}$/);
    const badLimit = await api.get("/accounts?limit=201");
    expect(badLimit.status).toBe(422);
    const badId = await api.get("/accounts/not-a-uuid");
    expect(badId.status).toBe(422);
  });

  test("TC-API-06 list endpoints page with cursors without gaps or duplicates", async ({ benoit: { api } }) => {
    const first = await api.ok("GET", "/accounts?limit=2");
    expect(first.items.length).toBeLessThanOrEqual(2);
    test.skip(!first.next_cursor, "Fewer than three accounts exist.");
    const second = await api.ok("GET", `/accounts?limit=2&cursor=${encodeURIComponent(first.next_cursor)}`);
    const both = await api.ok("GET", "/accounts?limit=4");
    expect([...first.items, ...second.items].map((a: any) => a.id)).toEqual(both.items.slice(0, first.items.length + second.items.length).map((a: any) => a.id));
  });
});
