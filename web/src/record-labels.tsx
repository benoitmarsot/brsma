// Author: benoitmarsot

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import type { Api, Page } from "./api";
import { withQuery } from "./api";
import { formatDecimal, usd } from "./financial-format";
import { DetailList, Field, Pages } from "./ui";

type Choice = { id: string; label: string };
export type Security = { id: string; name: string; symbol: string; status: string };
export const securityLabel = (record: Security) => `${record.symbol} — ${record.name}`;
export const dateTime = (value: string) => new Date(value).toLocaleString();
export const transactionLabel = (record: { type: string; trade_date: string }) => `${record.type} · ${record.trade_date}`;
export const lotLabel = (record: { acquired_date: string; remaining_quantity: string; remaining_cost_basis: string; created_at?: string }) =>
  `${record.acquired_date} · ${formatDecimal(record.remaining_quantity)} units · ${usd(record.remaining_cost_basis)} basis${record.created_at ? ` · ${dateTime(record.created_at)}` : ""}`;

type Kind = "account" | "household" | "sleeve" | "security" | "transaction" | "tax lot";

export function RecordLabel({ api, kind, id, accountPath }: {
  api: Api; kind: Kind; id: string; accountPath?: string | undefined;
}) {
  const [result, setResult] = useState<{ path: string; label: string }>();
  const key = encodeURIComponent(id);
  const path = kind === "account" ? `/accounts/${key}` : kind === "household" ? `/households/${key}`
    : kind === "security" && !accountPath ? `/securities/${key}`
    : !accountPath ? "" : kind === "security" ? withQuery(`${accountPath}/securities`, { security_id: id })
      : `${accountPath}/${kind === "tax lot" ? "tax-lots" : `${kind}s`}/${key}`;
  const unavailable = `${kind[0]?.toUpperCase()}${kind.slice(1)} name unavailable`;
  useEffect(() => {
    if (!path) return;
    const request = new AbortController();
    const options = { signal: request.signal };
    const lookup = kind === "security" ? accountPath
      ? api<Page<Security>>(path, options).then(({ items }) => items[0] && securityLabel(items[0]))
      : api<Security>(path, options).then(securityLabel)
      : kind === "transaction" ? api<Parameters<typeof transactionLabel>[0]>(path, options).then(transactionLabel)
        : kind === "tax lot" ? api<Parameters<typeof lotLabel>[0]>(path, options).then(lotLabel)
          : api<{ name: string }>(path, options).then((record) => record.name);
    void lookup.then(
      (label) => { if (!request.signal.aborted) setResult({ path, label: label || unavailable }); },
      () => { if (!request.signal.aborted) setResult({ path, label: unavailable }); },
    );
    return () => request.abort();
  }, [api, accountPath, kind, path, unavailable]);
  return <>{!path ? unavailable : result?.path === path ? result.label : "Looking up name…"}</>;
}

const referenceKinds = new Map<string, Kind>([
  ["account_id", "account"], ["household_id", "household"], ["sleeve_id", "sleeve"],
  ["security_id", "security"], ["transaction_id", "transaction"], ["reverses_id", "transaction"],
  ["lot_id", "tax lot"], ["tax_lot_id", "tax lot"], ["created_lot_ids", "tax lot"],
]);
const fieldLabel = (key: string) => key.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
const decimalFields = new Set([
  "amount", "signed_amount", "quantity", "remaining_quantity", "unit_price", "price", "fees",
  "cash_balance", "nav", "net_cash_flow", "requested_net_cash_flow", "asset_value",
  "adjusted_cost_basis", "remaining_cost_basis", "estimated_gain_loss",
]);
const decimalString = /^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i;
const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export function RecordFields({ api, record, accountPath }: { api: Api; record: Record<string, unknown>; accountPath?: string }) {
  const path = typeof record.account_id === "string" ? `/accounts/${encodeURIComponent(record.account_id)}` : accountPath;
  return <DetailList entries={Object.entries(record).filter(([key]) => key !== "id").map(([key, value]) => {
    const kind = referenceKinds.get(key);
    if (decimalFields.has(key) && (typeof value === "number" || (typeof value === "string" && decimalString.test(value)))) {
      return [fieldLabel(key), formatDecimal(value)];
    }
    return [fieldLabel(kind ? key.replace(/_ids?$/, "") : key), renderValue(value, kind)];
  })} />;

  function renderValue(value: unknown, kind?: Kind): ReactNode {
    if (kind && typeof value === "string") return <RecordLabel api={api} kind={kind} id={value} accountPath={path} />;
    if (Array.isArray(value)) return value.length > 0
      ? <ul>{value.map((item, index) => <li key={index}>{renderValue(item, kind)}</li>)}</ul> : null;
    if (isRecord(value)) return <RecordFields api={api} record={value} {...(path ? { accountPath: path } : {})} />;
    return value == null ? null : String(value);
  }
}

export function Picker<T extends { id: string }>({ api, url, label, name, help, options, empty, required, onChange }: {
  api: Api; url: string; label: string; name: string; help: string;
  options: (items: T[]) => Choice[]; empty: string; required?: boolean; onChange?: (id: string) => void;
}) {
  const [choice, setChoice] = useState<Choice>();
  return <Pages<Page<T>> api={api} url={url} loadOptions showRefresh={false}>
    {({ items }) => {
      const available = options(items);
      return <Field label={label} help={help}>{(id) => <select id={id} name={name} required={required}
        value={choice?.id ?? ""} onChange={(event) => {
          const next = available.find((item) => item.id === event.target.value);
          setChoice(next);
          onChange?.(next?.id ?? "");
        }}>
        <option value="">{empty}</option>
        {choice && !available.some((item) => item.id === choice.id) && <option value={choice.id}>{choice.label}</option>}
        {available.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select>}</Field>;
    }}
  </Pages>;
}
