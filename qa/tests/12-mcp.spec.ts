// Author: benoitmarsot

import { API_URL, expect, test } from "./fixtures";

const MCP_URL = process.env.QA_MCP_URL;
const initialize = { jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "brsma-qa", version: "1" } } };
const headers = { "content-type": "application/json", accept: "application/json, text/event-stream" };

test.describe("External MCP endpoint", () => {
  test("TC-MCP-01 when MCP is not enabled the endpoint is not exposed", async ({ request }) => {
    test.skip(!!MCP_URL, "QA_MCP_URL is set: MCP is expected to be enabled.");
    const response = await request.post(`${API_URL}/mcp`, { headers, data: initialize });
    expect(response.status()).toBe(404);
  });

  test("TC-MCP-02 MCP rejects unauthenticated clients and advertises protected-resource metadata", async ({ request }) => {
    test.skip(!MCP_URL, "Set QA_MCP_URL (for example http://127.0.0.1:8000/mcp) after enabling MCP per doc/SETUP.md.");
    const response = await request.post(MCP_URL!, { headers, data: initialize });
    expect(response.status()).toBe(401);
    expect(response.headers()["www-authenticate"]).toContain("resource_metadata");
    const origin = new URL(MCP_URL!).origin;
    const metadata = await request.get(`${origin}/.well-known/oauth-protected-resource/mcp`);
    expect(metadata.status()).toBe(200);
    expect((await metadata.json()).authorization_servers?.length).toBeGreaterThan(0);
  });

  test("TC-MCP-03 an MCP token can list portfolio tools", async ({ request }) => {
    const token = process.env.QA_MCP_TOKEN;
    test.skip(!MCP_URL || !token, "Set QA_MCP_URL and QA_MCP_TOKEN (a Keycloak token for the MCP resource with mcp:use).");
    const auth = { ...headers, authorization: `Bearer ${token}` };
    const init = await request.post(MCP_URL!, { headers: auth, data: initialize });
    expect(init.status()).toBe(200);
    const session = init.headers()["mcp-session-id"];
    const sessionHeaders = { ...auth, ...(session ? { "mcp-session-id": session } : {}) };
    await request.post(MCP_URL!, { headers: sessionHeaders, data: { jsonrpc: "2.0", method: "notifications/initialized" } });
    const tools = await request.post(MCP_URL!, { headers: sessionHeaders, data: { jsonrpc: "2.0", id: 2, method: "tools/list" } });
    expect(tools.status()).toBe(200);
    expect(await tools.text()).toContain("\"tools\"");
  });
});
