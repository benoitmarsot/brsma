// Author: benoitmarsot

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode, RefObject } from "react";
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
  help?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <div className="field-label"><label htmlFor={id}>{label}</label>{help && <Help label={label}>{help}</Help>}</div>
      {children(id)}
    </div>
  );
}

export function Panel({ title, description, children }: {
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return <section className="panel"><h2>{title}</h2>{description && <p className="muted">{description}</p>}{children}</section>;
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

type ScrollPage = { next_cursor: string | null; items?: { id: string }[] };
type PagesProps<T> = Omit<ReadProps<T>, "revision"> & {
  showRefresh?: boolean;
  loadOptions?: boolean;
  prependIn?: RefObject<HTMLDivElement | null>;
  merge?: (previous: T, page: T) => T;
};

function appendPage<T extends ScrollPage>(previous: T, page: T): T {
  if (!previous.items || !page.items) return page;
  const seen = new Set(previous.items.map((row) => row.id));
  return { ...page, items: [...previous.items, ...page.items.filter((row) => !seen.has(row.id))] };
}

export function Pages<T extends ScrollPage>({ url, ...props }: PagesProps<T>) {
  const [reload, setReload] = useState(0);
  return <PageRequest key={`${url}:${reload}`} url={url} {...props} onRefresh={() => setReload((value) => value + 1)} />;
}

function PageRequest<T extends ScrollPage>({
  api, url, children, showRefresh = true, loadOptions, prependIn, merge = appendPage, onRefresh,
}: PagesProps<T> & { onRefresh: () => void }) {
  const [data, setData] = useState<T>();
  const [cursor, setCursor] = useState<string | null | undefined>(null);
  const [error, setError] = useState("");
  const marker = useRef<HTMLDivElement>(null);
  const previousScroll = useRef<{ top: number; height: number } | null>(null);
  const next = data?.next_cursor;

  useEffect(() => {
    if (cursor === undefined) return;
    const request = new AbortController();
    const pageUrl = cursor === null ? url : `${url}${url.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}`;
    api<T>(pageUrl, { signal: request.signal }).then(
      (page) => {
        if (request.signal.aborted) return;
        const scroll = cursor !== null ? prependIn?.current : null;
        if (scroll) previousScroll.current = { top: scroll.scrollTop, height: scroll.scrollHeight };
        setData(data ? merge(data, page) : page);
        setCursor(undefined);
      },
      (error: unknown) => {
        if (request.signal.aborted) return;
        setError(message(error));
        setCursor(undefined);
      },
    );
    return () => request.abort();
  }, [api, url, cursor, data, merge, prependIn]);

  useLayoutEffect(() => {
    const scroll = prependIn?.current;
    const before = previousScroll.current;
    if (scroll && before) scroll.scrollTop = before.top + scroll.scrollHeight - before.height;
    previousScroll.current = null;
  }, [data, prependIn]);

  useEffect(() => {
    const target = marker.current;
    if (!target || !next || cursor !== undefined || error) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        observer.disconnect();
        setCursor(next);
      }
    }, { root: prependIn?.current ?? null });
    observer.observe(target);
    return () => observer.disconnect();
  }, [next, cursor, error, prependIn]);

  const more = <div ref={marker} className="scroll-marker">
    {cursor !== undefined && <p role="status" className={prependIn && data ? "scroll-loading-older" : undefined}>
      {data ? "Loading more..." : "Loading..."}
    </p>}
    {error && <>
      <p role="alert">{error}</p>
      <button type="button" className="secondary" onClick={() => {
        setError("");
        setCursor(next ?? null);
      }}>Retry</button>
    </>}
  </div>;
  return (
    <>
      {showRefresh && <div className="actions">
        <button type="button" className="secondary" onClick={onRefresh}>Refresh</button>
      </div>}
      {(prependIn || loadOptions) && more}
      {data && children(data)}
      {!prependIn && !loadOptions && more}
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
