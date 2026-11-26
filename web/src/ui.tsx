import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import type { Api } from "./api";

export function Help({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="help">
      <summary aria-label={`Help: ${label}`} title={`Help: ${label}`}>?</summary>
      <p>{children}</p>
    </details>
  );
}

export function Field({ label, help, children }: {
  label: string;
  help: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <div className="field-label"><label htmlFor={id}>{label}</label><Help label={label}>{help}</Help></div>
      {children(id)}
    </div>
  );
}

export function Panel({ title, description, children }: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return <section className="panel"><h2>{title}</h2><p className="muted">{description}</p>{children}</section>;
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}

type ReadProps<T> = { api: Api; url: string; revision?: number | undefined; children: (data: T) => ReactNode };

export function Read<T>({ api, url, revision, children }: ReadProps<T>) {
  return <ReadRequest key={url} api={api} url={url} revision={revision}>{children}</ReadRequest>;
}

function ReadRequest<T>({ api, url, revision, children }: ReadProps<T>) {
  const [result, setResult] = useState<{ data: T } | { error: string } | null>(null);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api<T>(url, { signal: controller.signal }).then(
      (data) => { if (!controller.signal.aborted) setResult({ data }); },
      (error: unknown) => { if (!controller.signal.aborted) setResult({ error: message(error) }); },
    );
    return () => controller.abort();
  }, [api, url, reload, revision]);
  function refresh() {
    setResult(null);
    setReload(reload + 1);
  }
  if (!result) return <p role="status">Loading...</p>;
  if ("error" in result) return <><p role="alert">{result.error}</p><button type="button" className="secondary" onClick={refresh}>Retry</button></>;
  return <>{children(result.data)}</>;
}

type PagesProps<T> = ReadProps<T> & { showRefresh?: boolean };

export function Pages<T extends { next_cursor: string | null }>({ url, ...props }: PagesProps<T>) {
  return <PageRequest key={url} url={url} {...props} />;
}

function PageRequest<T extends { next_cursor: string | null }>({ api, url, revision, children, showRefresh = true }: PagesProps<T>) {
  const [trail, setTrail] = useState<string[]>([]);
  const [reload, setReload] = useState(0);
  const cursor = trail.at(-1);
  const pageUrl = cursor ? `${url}${url.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}` : url;
  return (
    <>
      {(showRefresh || cursor) && (
        <div className="actions page-actions">
          {showRefresh && <button type="button" className="secondary" onClick={() => { setTrail([]); setReload(reload + 1); }}>Refresh from first page</button>}
          {cursor && <button type="button" className="secondary" onClick={() => setTrail(trail.slice(0, -1))}>Previous page</button>}
        </div>
      )}
      <Read<T> key={reload} api={api} url={pageUrl} revision={cursor ? undefined : revision}>
        {(page) => <>{children(page)}{page.next_cursor && (
          <button type="button" className="secondary" onClick={() => {
            if (page.next_cursor) setTrail([...trail, page.next_cursor]);
          }}>Next page</button>
        )}</>}
      </Read>
    </>
  );
}

export function useWrite(api: Api) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const busy = useRef(false);
  const retryKeys = useRef(new Map<string, string>());
  async function write<T>(path: string, payload: object, version?: number): Promise<T | undefined> {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    const body = JSON.stringify(payload);
    const fingerprint = `${path}\n${body}`;
    try {
      const headers = new Headers();
      if (version === undefined) {
        const key = retryKeys.current.get(fingerprint) ?? crypto.randomUUID();
        retryKeys.current.set(fingerprint, key);
        headers.set("Idempotency-Key", key);
      } else {
        headers.set("If-Match", `"${version}"`);
      }
      const result = await api<T>(path, { method: version === undefined ? "POST" : "PATCH", body, headers });
      retryKeys.current.delete(fingerprint);
      return result;
    } catch (error) {
      setError(message(error));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }
  return { write, pending, error };
}

export function FormActions({ submit, demo }: { submit: string; demo?: () => void }) {
  return (
    <div className="actions">
      <button type="submit">{submit}</button>
      {demo && <button type="button" className="secondary" onClick={demo}>Fill demo data</button>}
    </div>
  );
}

export function formValues(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  return Object.fromEntries([...new FormData(event.currentTarget)].map(([key, value]) => [key, String(value).trim()]));
}

export const demoSuffix = () => crypto.randomUUID().slice(0, 8).toUpperCase();

export function DetailList({ entries }: { entries: [string, ReactNode][] }) {
  return <dl className="facts">{entries.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value ?? "—"}</dd></div>)}</dl>;
}

export function Table({ headings, rows }: { headings: string[]; rows: { id: string; cells: ReactNode[] }[] }) {
  if (!rows.length) return <p className="muted">No records found.</p>;
  return (
    <div className="table-scroll">
      <table>
        <thead><tr>{headings.map((heading) => <th key={heading} scope="col">{heading}</th>)}</tr></thead>
        <tbody>{rows.map(({ id, cells }) => <tr key={id}>{cells.map((cell, index) => <td key={headings[index]}>{cell ?? "—"}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}
