// Author: benoitmarsot

export type Api = {
  <T>(path: string, options?: RequestInit): Promise<T>;
  stream(path: string, options: RequestInit): Promise<ReadableStream<Uint8Array>>;
};

export type Page<T> = {
  items: T[];
  next_cursor: string | null;
};

export function createApi(accessToken: () => Promise<string>): Api {
  async function send(path: string, options: RequestInit = {}): Promise<Response> {
    const headers = new Headers(options.headers);
    headers.set("Authorization", `Bearer ${await accessToken()}`);
    if (options.body) headers.set("Content-Type", "application/json");
    const response = await fetch(`/api/v1${path}`, { ...options, headers, redirect: "error", cache: "no-store" });
    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      const fieldErrors: unknown = problem?.field_errors;
      const details = [
        typeof problem?.detail === "string" ? problem.detail : `Request failed (HTTP ${response.status}).`,
        response.status === 401 ? "Check that the web client token has the API audience and tenant claim." : "",
        response.status === 412 || problem?.code === "STALE_VERSION" || problem?.code === "SNAPSHOT_CHANGED"
          ? "Refresh and try again with the latest data." : "",
        ...(Array.isArray(fieldErrors) ? fieldErrors.flatMap((entry: unknown) =>
          entry && typeof entry === "object" && "field" in entry && typeof entry.field === "string"
            && "message" in entry && typeof entry.message === "string" ? [`${entry.field}: ${entry.message}`] : []
        ) : []),
        typeof problem?.request_id === "string" ? `Request ID: ${problem.request_id}` : "",
      ];
      throw new Error(details.filter(Boolean).join(" "));
    }
    return response;
  }
  return Object.assign(
    async <T>(path: string, options?: RequestInit): Promise<T> => (await send(path, options)).json(),
    {
      async stream(path: string, options: RequestInit) {
        const response = await send(path, options);
        if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
          throw new Error("The API did not return a workflow stream.");
        }
        return response.body;
      },
    },
  );
}

export function withQuery(path: string, fields: Record<string, string>) {
  const query = new URLSearchParams(Object.entries(fields).filter(([, value]) => value !== ""));
  return query.size ? `${path}?${query}` : path;
}
