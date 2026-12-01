// Author: benoitmarsot

import { useState } from "react";
import type { FormEvent } from "react";
import { withQuery } from "./api";
import type { Api, Page } from "./api";
import { formatDecimal } from "./financial-format";
import { DetailList, Field, Pages, Panel, Read, Table, formValues, message, useWrite } from "./ui";

type CatalogSecurity = {
  id: string; symbol: string; name: string; status: "ACTIVE" | "ARCHIVED"; version: number;
  asset_class: string | null; sector: string | null; esg_tags: string[]; quantity_increment: string;
};
type AlpacaMatch = {
  asset_id: string; symbol: string; name: string; exchange: string; status: "active" | "inactive";
};
type Lookup = { existing: Page<CatalogSecurity> } | { match: AlpacaMatch };
const path = "/securities";
const symbolPattern = "[a-zA-Z][a-zA-Z0-9.\\-]{0,31}";

export function AlpacaImport({ api, canWrite, onSelect, onImporting, inModel = false }: {
  api: Api; canWrite: boolean; onSelect: (item: CatalogSecurity, imported: boolean) => void;
  onImporting?: (pending: boolean) => void; inModel?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Lookup>();
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const { write, pending, error } = useWrite(api);
  async function lookup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setResult(undefined);
    setSearchError("");
    setSearching(true);
    const symbol = query.trim().toUpperCase();
    try {
      const existing = await api<Page<CatalogSecurity>>(withQuery(path, { symbol, limit: "2" }));
      setResult(existing.items.length ? { existing } : {
        match: await api<AlpacaMatch>(withQuery(`${path}/lookup`, { symbol })),
      });
    } catch (failure) {
      setSearchError(message(failure));
    } finally {
      setSearching(false);
    }
  }
  return <div className="subpanel">
    <form onSubmit={lookup}><fieldset disabled={searching || pending}>
      <Field label="Ticker" help="Search the catalog first. A missing ticker is looked up on Alpaca.">
        {(id) => <input id={id} pattern={symbolPattern} required value={query} maxLength={32}
          onChange={(event) => { setQuery(event.target.value); setResult(undefined); setSearchError(""); }} />}
      </Field>
      <button type="submit">{searching ? "Looking up…" : "Look up ticker"}</button>
    </fieldset></form>
    {searchError && <p role="alert">{searchError}</p>}
    {result && "existing" in result && <>
      <p>Already in the catalog:</p>
      <ul>{result.existing.items.map((item) => <li key={item.id}>
        {item.symbol} — {item.name} ({item.status})
        {(!inModel || item.status === "ACTIVE") && <button type="button" className="secondary"
          onClick={() => onSelect(item, false)}>{inModel ? "Add allocation" : "Open security"}</button>}
      </li>)}</ul>
      {result.existing.next_cursor && <p>More entries match this ticker. Open the Securities screen to review them.</p>}
    </>}
    {result && "match" in result && <>
      <p>{result.match.symbol} — {result.match.name} ({result.match.exchange}, {result.match.status})</p>
      {canWrite && result.match.status === "active" ?
        <button type="button" disabled={pending} onClick={async () => {
          onImporting?.(true);
          try {
            const item = await write<CatalogSecurity>(`${path}/import`, {
              symbol: result.match.symbol, asset_id: result.match.asset_id,
            });
            if (item) { setResult(undefined); setQuery(""); onSelect(item, true); }
          } finally {
            onImporting?.(false);
          }
        }}>{inModel ? "Import and add allocation" : "Add to catalog"}</button> :
        <p>{result.match.status !== "active" ? "Only active securities can be imported." : "Importing requires ledger write access."}</p>}
      {error && <p role="alert">{error}</p>}
    </>}
  </div>;
}

export function SecuritiesWorkspace({ api, canRead, canWrite }: { api: Api; canRead: boolean; canWrite: boolean }) {
  const [selected, setSelected] = useState("");
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [symbol, setSymbol] = useState("");
  function saved(item: CatalogSecurity) {
    setSelected(item.id);
    setRevision((value) => value + 1);
    setNotice(`${item.symbol} saved in the catalog.`);
  }
  if (!canRead) return <Panel title="Securities"><p>Viewing the catalog requires ledger read access.</p></Panel>;
  return <>
    <Panel title="Securities catalog" description="These securities are available to models and accounts across this tenant.">
      {notice && <p role="status">{notice}</p>}
      <form onSubmit={(event) => setSymbol(formValues(event).symbol?.toUpperCase() ?? "")}>
        <Field label="Filter by exact ticker">{(id) => <input id={id} name="symbol" pattern={symbolPattern}
          maxLength={32} placeholder="All tickers" />}</Field>
        <button type="submit" className="secondary">Filter catalog</button>
      </form>
      <Pages<Page<CatalogSecurity>> key={revision} api={api} url={withQuery(path, { symbol })}>
        {({ items }) => <Table headings={["Ticker", "Name", "Sector", "Status", "Action"]} rows={items.map((item) => ({
          id: item.id, cells: [item.symbol, item.name, item.sector, item.status,
            <button type="button" className="secondary" aria-pressed={selected === item.id}
              onClick={() => setSelected(item.id)}>Open {item.symbol}</button>],
        }))} />}
      </Pages>
    </Panel>
    <Panel title="Look up or import a security" description="Adding to the catalog does not change any positions or place a trade.">
      <AlpacaImport api={api} canWrite={canWrite} onSelect={(item, imported) => {
        if (imported) saved(item);
        else setSelected(item.id);
      }} />
    </Panel>
    {selected && <Read<CatalogSecurity> api={api} url={`${path}/${selected}`} revision={revision}>
      {(item) => <Panel title={`${item.symbol} — ${item.name}`}>
        <DetailList entries={[
          ["Status", item.status], ["Asset class", item.asset_class], ["Sector", item.sector],
          ["ESG tags", item.esg_tags.join(", ") || null], ["Quantity increment", formatDecimal(item.quantity_increment)],
        ]} />
        {canWrite && <SecurityEditor key={`${item.id}:${item.version}`} api={api} item={item} onSaved={saved} />}
        <button type="button" className="secondary" onClick={() => setSelected("")}>Close security</button>
      </Panel>}
    </Read>}
  </>;
}

function SecurityEditor({ api, item, onSaved }: { api: Api; item: CatalogSecurity; onSaved: (item: CatalogSecurity) => void }) {
  const { write, pending, error } = useWrite(api);
  async function submit(event: FormEvent<HTMLFormElement>) {
    const { name, sector, tags, status } = formValues(event);
    const result = await write<CatalogSecurity>(`${path}/${item.id}`, {
      name, sector: sector || null, esg_tags: (tags ?? "").split(/\r?\n/).map((tag) => tag.trim()).filter(Boolean), status,
    }, item.version);
    if (result) onSaved(result);
  }
  return <form onSubmit={submit}><fieldset disabled={pending}>
    <Field label="Display name">{(id) => <input id={id} name="name" required maxLength={200} defaultValue={item.name} />}</Field>
    <Field label="Sector code">{(id) => <input id={id} name="sector" maxLength={64} defaultValue={item.sector ?? ""} />}</Field>
    <Field label="ESG tags" help="Enter one code per line. Codes are stored in uppercase.">
      {(id) => <textarea id={id} name="tags" maxLength={6500} defaultValue={item.esg_tags.join("\n")} />}
    </Field>
    <Field label="Status" help="A security can be archived only when the tenant has no open holdings in it. Past references are preserved.">
      {(id) => <select id={id} name="status" defaultValue={item.status}>
        <option value="ACTIVE">Active</option><option value="ARCHIVED">Archived</option>
      </select>}
    </Field>
    <button type="submit">Save security</button>
    {error && <p role="alert">{error}</p>}
  </fieldset></form>;
}
