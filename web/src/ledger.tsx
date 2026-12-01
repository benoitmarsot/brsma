// Author: benoitmarsot

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { withQuery } from "./api";
import type { Api, Page } from "./api";
import { formatDecimal, usd } from "./financial-format";
import type { Sleeve } from "./phase-one";
import { lotLabel, Picker, RecordLabel, securityLabel, transactionLabel } from "./record-labels";
import type { Security } from "./record-labels";
import { DetailList, Field, FormActions, Help, Pages, Panel, Read, Table, demoSuffix, formValues, message, today, useWrite } from "./ui";

const eventTypes = ["DEPOSIT", "WITHDRAWAL", "DIVIDEND", "BUY", "SELL"] as const;
type EventType = typeof eventTypes[number];
type LedgerPage<T> = Page<T> & { ledger_version: number };
type Transaction = {
  id: string; type: EventType | "REVERSAL"; trade_date: string; sleeve_id: string; security_id: string | null;
  quantity: string | null; unit_price: string | null; amount: string | null; fees: string;
  lot_method: string | null; source: string; external_event_id: string | null; reverses_id: string | null;
  reason: string | null; actor_id: string; recorded_at: string; ledger_version: number;
};
type Disposal = {
  id: string; tax_lot_id: string; quantity: string; basis_removed: string; net_proceeds: string;
  realized_gain_loss: string; holding_period_class: string;
  sell_transaction_id?: string; reversed_by_transaction_id?: string | null;
};
type TransactionDetail = Transaction & {
  cash_entries: { id: string; signed_amount: string; currency: string }[];
  created_lot_ids: string[];
  disposals: Disposal[];
};
type Holding = { id: string; sleeve_id: string; security_id: string; quantity: string; adjusted_cost_basis: string };
type HoldingsPage = LedgerPage<Holding> & { cash_balance: string; currency: string };
type TaxLot = {
  id: string; sleeve_id: string; security_id: string; acquired_date: string; opening_transaction_id: string;
  original_quantity: string; original_cost_basis: string; remaining_quantity: string;
  remaining_cost_basis: string; opening_reversed_by_transaction_id: string | null;
  created_at: string;
};
type LotDetail = TaxLot & { ledger_version: number; disposals: Disposal[]; next_cursor: string | null };
const appendDisposals = (previous: LotDetail, page: LotDetail): LotDetail =>
  ({ ...page, disposals: [...previous.disposals, ...page.disposals] });
type Audit = {
  id: string; actor_id: string; request_id: string; resource_type: string; resource_id: string; transaction_id: string | null;
  action: string; reason: string | null; changes: Record<string, unknown>; created_at: string;
};
type LedgerTab = "Transactions" | "Holdings" | "Tax lots" | "Audit";

const displayDateTime = (value: string) => new Date(value).toLocaleString();
const moneyPattern = "[0-9]{1,20}(\\.[0-9]{1,8})?";
const unitsPattern = "[0-9]{1,16}(\\.[0-9]{1,12})?";

export function Ledger({ api, accountId, canPost, tab }: { api: Api; accountId: string; canPost: boolean; tab: LedgerTab }) {
  const accountPath = `/accounts/${accountId}`;
  if (tab === "Transactions") return <Transactions api={api} path={accountPath} canPost={canPost} />;
  if (tab === "Holdings") return <Holdings api={api} path={accountPath} />;
  if (tab === "Tax lots") return <TaxLots api={api} path={accountPath} />;
  return <AuditHistory api={api} path={accountPath} />;
}

type Filter = { name: string; label: string; help: string; type?: "date"; options?: readonly string[]; maxLength?: number };
const transactionFilters: Filter[] = [
  { name: "type", label: "Event type", help: "Choose an event type or include every type.", options: [...eventTypes, "REVERSAL"] },
  { name: "from_date", label: "From date", help: "Include trades from this date onward.", type: "date" },
  { name: "to_date", label: "To date", help: "Include trades up to and including this date.", type: "date" },
  { name: "external_event_id", label: "External event ID", help: "Match an exact event identifier from a source system.", maxLength: 200 },
];
const lotFilters: Filter[] = [
  { name: "state", label: "Lot state", help: "Open lots have remaining units. Closed lots have no remaining units.", options: ["OPEN", "CLOSED"] },
];

function Filters({ api, path, fields, includeSecurity = false, onApply }: {
  api: Api; path: string; fields: Filter[]; includeSecurity?: boolean; onApply: (query: Record<string, string>) => void;
}) {
  const [reset, setReset] = useState(0);
  const [sleeve, setSleeve] = useState("");
  const [security, setSecurity] = useState("");
  return (
    <details className="subpanel">
      <summary>Filters</summary>
      <form key={reset} onSubmit={(event) => onApply({ ...formValues(event), sleeve_id: sleeve, security_id: security })}>
        <p className="muted">Leave fields blank to include all records, then apply the filters.</p>
        <div className="field-grid">
          <Picker<Sleeve> api={api} url={`${path}/sleeves`} label="Sleeve" name="sleeve_id"
            help="Choose a sleeve by name, or show all sleeves." empty="All sleeves"
            options={(items) => items.map((item) => ({ id: item.id, label: item.name }))} onChange={setSleeve} />
          {includeSecurity && <Picker<Security> api={api} url={`${path}/securities`} label="Security"
            name="security_id" help="Choose a security by symbol and name, or show all securities." empty="All securities"
            options={(items) => items.map((item) => ({ id: item.id, label: securityLabel(item) }))} onChange={setSecurity} />}
          {fields.map((field) => <Field key={field.name} label={field.label} help={field.help}>
            {(id) => field.options ? <select id={id} name={field.name}>
              <option value="">All</option>{field.options.map((option) => <option key={option}>{option}</option>)}
            </select> : <input id={id} name={field.name} type={field.type ?? "text"} maxLength={field.maxLength} />}
          </Field>)}
        </div>
        <div className="actions">
          <button type="submit" className="secondary">Apply filters</button>
          <button type="button" className="secondary" onClick={() => {
            setReset(reset + 1); setSleeve(""); setSecurity(""); onApply({});
          }}>Clear filters</button>
        </div>
      </form>
    </details>
  );
}

function Transactions({ api, path, canPost }: { api: Api; path: string; canPost: boolean }) {
  const base = `${path}/transactions`;
  const [query, setQuery] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState("");
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);
  function posted(event: TransactionDetail) {
    setNotice(`${transactionLabel(event)} posted.`);
    setSelected(event.id);
    setRevision((value) => value + 1);
  }
  return (
    <>
      <div className={canPost ? "split" : undefined}>
        <Panel title="Transactions" description="Review immutable ledger events. Use the details view to see cash entries, created lots, and disposals.">
          {notice && <p className="wrap" role="status">{notice}</p>}
          <Filters api={api} path={path} fields={transactionFilters} onApply={(value) => { setSelected(""); setQuery(value); }} />
          <Pages<LedgerPage<Transaction>> key={revision} api={api} url={withQuery(base, query)}>
            {({ items, ledger_version }) => <><p className="muted">Ledger version {ledger_version}</p>
              <Table headings={["Trade date", "Event", "Amount", "Units", "Action"]} rows={items.map((event) => ({
                id: event.id, cells: [event.trade_date, event.type, usd(event.amount), formatDecimal(event.quantity),
                  <button type="button" className="secondary" onClick={() => setSelected(event.id)}>Details</button>],
              }))} />
            </>}
          </Pages>
        </Panel>
        {canPost && <PostForm api={api} path={path} onSaved={posted} />}
      </div>
      {selected && <Panel title="Transaction details" description="Recorded values and the ledger effects of this event.">
        <button type="button" className="secondary" onClick={() => setSelected("")}>Close details</button>
        <Read<TransactionDetail> key={revision} api={api} url={`${base}/${selected}`}>
          {(event) => <>
            <DetailList entries={[
              ["Type", event.type], ["Trade date", event.trade_date],
              ["Sleeve", <RecordLabel api={api} kind="sleeve" id={event.sleeve_id} accountPath={path} />],
              ["Security", event.security_id && <RecordLabel api={api} kind="security" id={event.security_id} accountPath={path} />],
              ["Amount", usd(event.amount)], ["Quantity", formatDecimal(event.quantity)], ["Unit price", usd(event.unit_price)],
              ["Fees", usd(event.fees)], ["Lot method", event.lot_method], ["Source", event.source], ["External event ID", event.external_event_id],
              ["Reverses transaction", event.reverses_id && <RecordLabel api={api} kind="transaction" id={event.reverses_id} accountPath={path} />],
              ["Reason", event.reason], ["Recorded at", displayDateTime(event.recorded_at)],
              ["Ledger version", event.ledger_version],
              ["Created lots", event.created_lot_ids.length ? <ul>{event.created_lot_ids.map((id) =>
                <li key={id}><RecordLabel api={api} kind="tax lot" id={id} accountPath={path} /></li>)}</ul> : null],
            ]} />
            <h3>Cash entries</h3>
            <Table headings={["Signed amount", "Currency"]} rows={event.cash_entries.map((entry) => ({
              id: entry.id, cells: [formatDecimal(entry.signed_amount), entry.currency],
            }))} />
            <h3>Lot disposals</h3>
            <Disposals api={api} path={path} rows={event.disposals} />
            <details><summary>Technical references</summary><DetailList entries={[
              ["Transaction ID", event.id], ["Recorded by (subject)", event.actor_id],
            ]} /></details>
            {canPost && event.type !== "REVERSAL" &&
              <ReversalForm api={api} url={`${base}/${event.id}/reverse`} onSaved={posted} />}
          </>}
        </Read>
      </Panel>}
    </>
  );
}

type EquityMatch = { asset_id: string; symbol: string; name: string; exchange: string; status: "active" | "inactive" };
type EquityPrice = { price: string; as_of: string };

function TradePrice({ api, url }: { api: Api; url: string }) {
  const [result, setResult] = useState<{ price: EquityPrice } | { error: string }>();
  const [manualPrice, setManualPrice] = useState<string>();
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    api<EquityPrice>(url, { signal: controller.signal }).then(
      (price) => { if (!controller.signal.aborted) setResult({ price }); },
      (error: unknown) => { if (!controller.signal.aborted) setResult({ error: message(error) }); },
    );
    return () => controller.abort();
  }, [api, url]);
  const trade = result && "price" in result ? result.price : undefined;
  return <Field label="Unit price (USD)" help="Editable mock price per unit, excluding fees. Alpaca's last reported trade is a starting value, not a quote for the trade date.">
    {(id) => <>
      <input id={id} name="unit_price" inputMode="decimal" pattern={unitsPattern}
        value={manualPrice ?? trade?.price ?? ""} onChange={(event) => setManualPrice(event.target.value)} required />
      {url && !result && <p className="muted" role="status">Looking up the latest price...</p>}
      {result && "error" in result && <p role="status">Enter a price manually. {result.error}</p>}
      {trade && <p className="muted">Alpaca IEX last trade: ${formatDecimal(trade.price)} at {displayDateTime(trade.as_of)}</p>}
    </>}
  </Field>;
}

function TransactionSecurityPicker({ api, path, type, onChange }: {
  api: Api; path: string; type: EventType; onChange: (id: string) => void;
}) {
  const [ticker, setTicker] = useState("");
  const [lookup, setLookup] = useState("");
  const [imported, setImported] = useState<Security>();
  const [selected, setSelected] = useState("");
  const { write, pending, error } = useWrite(api);
  const base = `${path}/securities`;
  const priceSymbol = imported?.symbol ?? (selected ? "" : lookup);
  const priceUrl = priceSymbol ? withQuery(`${base}/price`, { symbol: priceSymbol })
    : selected ? `${base}/${selected}/price` : "";
  const lookupTicker = () => setLookup(ticker.trim().toUpperCase());
  return <>
    {imported ? <div className="subpanel">
      <p>Security: {securityLabel(imported)}</p>
      <input type="hidden" name="security_id" value={imported.id} />
      <button type="button" className="secondary" onClick={() => {
        setImported(undefined); setSelected(""); setLookup(""); setTicker(""); onChange("");
      }}>Choose another security</button>
    </div> : <>
    <Picker<Security> api={api} url={base} label="Security" name="security_id"
      help="Choose by symbol and name. Buys require an active security."
      empty="Choose a security" required options={(items) => items.filter((item) => type !== "BUY" || item.status === "ACTIVE")
        .map((item) => ({ id: item.id, label: securityLabel(item) }))}
      onChange={(id) => { setSelected(id); onChange(id); }} />
    {type === "BUY" && <div className="subpanel">
      <Field label="Alpaca ticker" help="Look up an exact US ticker if the security is not already in the list.">
        {(id) => <input id={id} value={ticker} maxLength={32} disabled={pending} onChange={(event) => {
          setTicker(event.target.value); setLookup("");
        }} onKeyDown={(event) => {
          if (event.key === "Enter") { event.preventDefault(); lookupTicker(); }
        }} />}
      </Field>
      <button type="button" className="secondary" disabled={pending || !ticker.trim()}
        onClick={lookupTicker}>Look up ticker</button>
      {lookup && <Read<EquityMatch> api={api} url={withQuery(`${base}/lookup`, { symbol: lookup })}>
        {(match) => <>
          <p>{match.symbol} - {match.name} ({match.exchange})</p>
          {match.status === "active" ? <button type="button" className="secondary" disabled={pending} onClick={async () => {
            const result = await write<Security>(`${base}/import`, { symbol: match.symbol, asset_id: match.asset_id });
            if (result) setImported(result);
          }}>Add security</button> : <p>This security is inactive and cannot be added.</p>}
        </>}
      </Read>}
      {error && <p role="alert">{error}</p>}
    </div>}
    </>}
    {(type === "BUY" || type === "SELL") && <TradePrice key={priceUrl} api={api} url={priceUrl} />}
  </>;
}

function PostForm({ api, path, onSaved }: { api: Api; path: string; onSaved: (event: TransactionDetail) => void }) {
  const [type, setType] = useState<EventType>("DEPOSIT");
  const [sleeve, setSleeve] = useState("");
  const [security, setSecurity] = useState("");
  const [method, setMethod] = useState("FIFO");
  const [lots, setLots] = useState<string[]>([]);
  const [chosenLots, setChosenLots] = useState<Record<string, TaxLot>>({});
  const [lotQuantities, setLotQuantities] = useState<Record<string, string>>({});
  const [preset, setPreset] = useState({ revision: 0, amount: "", source: "API", external: "" });
  const [inputError, setInputError] = useState("");
  const { write, pending, error } = useWrite(api);
  const trade = type === "BUY" || type === "SELL";
  const specific = type === "SELL" && method === "SPECIFIC_ID";
  function clearLots() {
    setLots([]);
    setChosenLots({});
    setLotQuantities({});
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    setInputError("");
    const values = formValues(event);
    if (!values.sleeve_id) { setInputError("Choose an active sleeve before posting."); return; }
    if ((trade || type === "DIVIDEND") && !values.security_id) { setInputError("Choose a security before posting."); return; }
    const lotIds = lots.map((key) => values[`id_${key}`]);
    if (specific && (!lotIds.length || lotIds.some((id) => !id) || new Set(lotIds).size !== lotIds.length)) {
      setInputError("Choose a different open lot for each row."); return;
    }
    const result = await write<TransactionDetail>(`${path}/transactions`, {
      type, sleeve_id: values.sleeve_id, trade_date: values.trade_date,
      source: values.source, external_event_id: values.external_event_id || null,
      ...(trade || type === "DIVIDEND" ? { security_id: values.security_id } : {}),
      ...(trade ? { quantity: values.quantity, unit_price: values.unit_price, fees: values.fees || "0" } : { amount: values.amount }),
      ...(type === "SELL" ? { lot_method: method } : {}),
      ...(specific ? { lots: lots.map((key) => ({ lot_id: values[`id_${key}`], quantity: values[`qty_${key}`] })) } : {}),
    });
    if (result) {
      setPreset({ revision: preset.revision + 1, amount: "", source: "API", external: "" });
      setSecurity("");
      clearLots();
      onSaved(result);
    }
  }
  return (
    <Panel title="Post a transaction" description="Record an event on its trade date. Posting changes the live ledger; demo data only fills the draft.">
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          <Field label="Event type" help="Deposits add cash, withdrawals remove it, dividends credit an existing position, buys open lots, and sells dispose of lots.">
            {(id) => <select id={id} value={type} onChange={(event) => {
              const next = eventTypes.find((value) => value === event.target.value);
              if (next) { setType(next); setSecurity(""); clearLots(); }
            }}>{eventTypes.map((option) => <option key={option}>{option}</option>)}</select>}
          </Field>
          <Picker<Sleeve> api={api} url={`${path}/sleeves`} label="Sleeve" name="sleeve_id"
            help="Choose the active sleeve that receives the cash or position change." empty="Choose a sleeve" required
            options={(items) => items.filter((item) => item.status === "ACTIVE").map((item) => ({
              id: item.id, label: `${item.name}${item.is_default ? " (default)" : ""}`,
            }))} onChange={(id) => { setSleeve(id); clearLots(); }} />
          <div className="field-grid" key={preset.revision}>
            <Field label="Trade date" help="The date the event happened, not the settlement date.">
              {(id) => <input id={id} type="date" name="trade_date" defaultValue={today()} required />}
            </Field>
            {(trade || type === "DIVIDEND") && <TransactionSecurityPicker key={type} api={api} path={path} type={type}
              onChange={(id) => { setSecurity(id); clearLots(); }} />}
            {trade ? <>
              <Field label="Quantity" help="Number of units traded. Use up to 12 digits after the decimal point.">
                {(id) => <input id={id} name="quantity" inputMode="decimal" pattern={unitsPattern} required />}
              </Field>
              <Field label="Fees (USD)" help="Total fees for the trade. Use up to eight digits after the decimal point; blank means zero.">
                {(id) => <input id={id} name="fees" inputMode="decimal" pattern={moneyPattern} placeholder="0" />}
              </Field>
            </> : <Field label="Amount (USD)" help="Enter a positive decimal without currency symbols or commas. The event type controls whether cash is added or removed.">
              {(id) => <input key={type} id={id} name="amount" inputMode="decimal" pattern={moneyPattern} defaultValue={type === "DEPOSIT" ? preset.amount : ""} required />}
            </Field>}
            {type === "SELL" && <Field label="Lot method" help="FIFO sells oldest lots first; LIFO sells newest first; HIFO sells highest unit basis first. Specific ID uses the lots and quantities you enter.">
              {(id) => <select id={id} value={method} onChange={(event) => setMethod(event.target.value)}>
                {["FIFO", "LIFO", "HIFO", "SPECIFIC_ID"].map((item) => <option key={item} value={item}>{item === "SPECIFIC_ID" ? "Specific ID" : item}</option>)}
              </select>}
            </Field>}
            <Field label="Source" help="The origin of the event (up to 64 characters). Keep API for normal manual entries.">
              {(id) => <input id={id} name="source" maxLength={64} defaultValue={preset.source} required />}
            </Field>
            <Field label="External event ID (optional)" help="A unique event identifier within the source system. Leave blank for a manual entry with no upstream ID.">
              {(id) => <input id={id} name="external_event_id" maxLength={200} defaultValue={preset.external} />}
            </Field>
          </div>
          {specific && <div className="subpanel">
            <p className="muted">Choose a different open lot per row. The selected quantities must add up to the sale quantity.</p>
            {!sleeve || !security ? <p>Choose a sleeve and security first.</p> : <>
              {lots.length > 0 && <Pages<LedgerPage<TaxLot>> api={api} loadOptions url={withQuery(`${path}/tax-lots`, {
                sleeve_id: sleeve, security_id: security, state: "OPEN",
              })}>{({ items }) => lots.map((key, index) => <div key={key} className="field-grid">
              <Field label={`Lot ${index + 1}`} help="Identify the lot by its acquisition date, remaining units, and cost basis.">
                {(id) => <select id={id} name={`id_${key}`} value={chosenLots[key]?.id ?? ""} required
                  onChange={(event) => {
                    const lot = items.find((item) => item.id === event.target.value);
                    setChosenLots((current) => {
                      const next = { ...current };
                      if (lot) next[key] = lot;
                      else delete next[key];
                      return next;
                    });
                  }}>
                  <option value="">Choose an open lot</option>
                  {chosenLots[key] && !items.some((lot) => lot.id === chosenLots[key]?.id) &&
                    <option value={chosenLots[key].id}>{lotLabel(chosenLots[key])}</option>}
                  {items.map((lot) => <option key={lot.id} value={lot.id} disabled={lots.some((other) =>
                    other !== key && chosenLots[other]?.id === lot.id)}>{lotLabel(lot)}</option>)}
                </select>}
              </Field>
              <Field label={`Lot ${index + 1} quantity`} help="Units to sell from this lot. Do not exceed the lot's remaining quantity.">
                {(id) => <input id={id} name={`qty_${key}`} inputMode="decimal" pattern={unitsPattern} required
                  value={lotQuantities[key] ?? ""} onChange={(event) => {
                    const quantity = event.target.value;
                    setLotQuantities((current) => ({ ...current, [key]: quantity }));
                  }} />}
              </Field>
              <button type="button" className="secondary" onClick={() => setLots(lots.filter((lot) => lot !== key))}>Remove lot {index + 1}</button>
            </div>)}</Pages>}
              <button type="button" className="secondary" disabled={lots.length >= 1000} onClick={() => setLots([...lots, crypto.randomUUID()])}>Add lot</button>
            </>}
          </div>}
          <FormActions submit="Post to ledger" demo={() => {
            setType("DEPOSIT");
            setSecurity("");
            clearLots();
            setInputError("");
            setPreset({ revision: preset.revision + 1, amount: "250.00", source: "BRSMA-DEMO", external: `DEMO-${demoSuffix()}` });
          }} />
          <Help label="Demo deposit">Fills a sample USD deposit dated today. Choose a real sleeve and review the draft before posting. Use demo data only in a development tenant.</Help>
        </fieldset>
        {(inputError || error) && <p role="alert">{inputError || error}</p>}
      </form>
    </Panel>
  );
}

function ReversalForm({ api, url, onSaved }: { api: Api; url: string; onSaved: (event: TransactionDetail) => void }) {
  const [reason, setReason] = useState("");
  const { write, pending, error } = useWrite(api);
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    if (!window.confirm("Append a reversal to the live ledger? The original event will remain in history.")) return;
    const result = await write<TransactionDetail>(url, { reason: values.reason });
    if (result) onSaved(result);
  }
  return <div className="subpanel">
    <h3>Reverse this transaction</h3>
    <p className="muted">Only the latest unreversed event can be reversed. Reversals append a correction and keep the original event visible.</p>
    <form onSubmit={submit}>
      <fieldset disabled={pending}>
        <Field label="Reversal reason" help="Explain why this event needs correction. This text is retained in the audit history (up to 500 characters).">
          {(id) => <textarea id={id} name="reason" value={reason} onChange={(event) => setReason(event.target.value)} required maxLength={500} />}
        </Field>
        <FormActions submit="Reverse transaction" demo={() => setReason("Demo correction: duplicate test event.")} />
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </form>
  </div>;
}

function Holdings({ api, path }: { api: Api; path: string }) {
  const [query, setQuery] = useState<Record<string, string>>({});
  return <Panel title="Holdings" description="Current trade-date positions and cash. This is not a settled-cash or market valuation report.">
    <Filters api={api} path={path} fields={[]} onApply={setQuery} />
    <Pages<HoldingsPage> api={api} url={withQuery(`${path}/holdings`, query)}>
      {({ items, cash_balance, currency, ledger_version }) => <>
        <DetailList entries={[["Total cash", `${formatDecimal(cash_balance)} ${currency}`], ["Ledger version", ledger_version]]} />
        <Table headings={["Sleeve", "Security", "Units", "Adjusted cost basis"]} rows={items.map((row) => ({
          id: row.id, cells: [
            <RecordLabel api={api} kind="sleeve" id={row.sleeve_id} accountPath={path} />,
            <RecordLabel api={api} kind="security" id={row.security_id} accountPath={path} />,
            formatDecimal(row.quantity), usd(row.adjusted_cost_basis),
          ],
        }))} />
      </>}
    </Pages>
  </Panel>;
}

function TaxLots({ api, path }: { api: Api; path: string }) {
  const [query, setQuery] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState("");
  return <>
    <Panel title="Tax lots" description="Review acquisition dates, remaining units, and cost basis. Lot balances change only through ledger events.">
      <Filters api={api} path={path} fields={lotFilters} includeSecurity onApply={(value) => { setSelected(""); setQuery(value); }} />
      <Pages<LedgerPage<TaxLot>> api={api} url={withQuery(`${path}/tax-lots`, query)}>
        {({ items, ledger_version }) => <><p className="muted">Ledger version {ledger_version}</p>
          <Table headings={["Acquired", "Security", "Remaining units", "Remaining basis", "Action"]} rows={items.map((lot) => ({
            id: lot.id, cells: [lot.acquired_date, <RecordLabel api={api} kind="security" id={lot.security_id} accountPath={path} />,
              formatDecimal(lot.remaining_quantity), usd(lot.remaining_cost_basis),
              <button type="button" className="secondary" onClick={() => setSelected(lot.id)}>Details</button>],
          }))} />
        </>}
      </Pages>
    </Panel>
    {selected && <Panel title="Lot details" description="Original and remaining lot balances. Reversed disposals remain visible for audit.">
      <button type="button" className="secondary" onClick={() => setSelected("")}>Close details</button>
      <Pages<LotDetail> api={api} url={`${path}/tax-lots/${selected}`} merge={appendDisposals}>
        {(lot) => <>
          <DetailList entries={[
            ["Sleeve", <RecordLabel api={api} kind="sleeve" id={lot.sleeve_id} accountPath={path} />],
            ["Security", <RecordLabel api={api} kind="security" id={lot.security_id} accountPath={path} />],
            ["Acquired", lot.acquired_date],
            ["Opening transaction", <RecordLabel api={api} kind="transaction" id={lot.opening_transaction_id} accountPath={path} />],
            ["Opening reversal", lot.opening_reversed_by_transaction_id && <RecordLabel api={api} kind="transaction"
              id={lot.opening_reversed_by_transaction_id} accountPath={path} />],
            ["Original quantity", formatDecimal(lot.original_quantity)], ["Remaining quantity", formatDecimal(lot.remaining_quantity)],
            ["Original basis", usd(lot.original_cost_basis)], ["Remaining basis", usd(lot.remaining_cost_basis)], ["Ledger version", lot.ledger_version],
          ]} />
          <h3>Disposals</h3>
          <Disposals api={api} path={path} rows={lot.disposals} showEvents />
          <details><summary>Technical references</summary><DetailList entries={[["Lot ID", lot.id]]} /></details>
        </>}
      </Pages>
    </Panel>}
  </>;
}

function Disposals({ api, path, rows, showEvents = false }: { api: Api; path: string; rows: Disposal[]; showEvents?: boolean }) {
  return <Table headings={[...(!showEvents ? ["Lot"] : []), "Units", "Removed basis", "Net proceeds", "Gain/loss", "Holding period",
    ...(showEvents ? ["Sell transaction", "Reversal"] : [])]} rows={rows.map((row) => ({
    id: row.id, cells: [...(!showEvents ? [<RecordLabel api={api} kind="tax lot" id={row.tax_lot_id} accountPath={path} />] : []),
      formatDecimal(row.quantity), usd(row.basis_removed), usd(row.net_proceeds), usd(row.realized_gain_loss), row.holding_period_class,
      ...(showEvents ? [row.sell_transaction_id, row.reversed_by_transaction_id].map((id) =>
        id && <RecordLabel api={api} kind="transaction" id={id} accountPath={path} />) : [])],
  }))} />;
}

function auditResource(api: Api, path: string, event: Audit) {
  const after = event.changes.after;
  if (after && typeof after === "object" && "name" in after && typeof after.name === "string") {
    return `${after.name} (${event.resource_type})`;
  }
  if (event.transaction_id) return <RecordLabel api={api} kind="transaction" id={event.transaction_id} accountPath={path} />;
  const kind = event.resource_type;
  return kind === "account" || kind === "sleeve" || kind === "household"
    ? <RecordLabel api={api} kind={kind} id={event.resource_id} accountPath={path} /> : kind;
}

function AuditHistory({ api, path }: { api: Api; path: string }) {
  const [selected, setSelected] = useState<Audit | null>(null);
  return <Panel title="Audit history" description="Review who changed this account, when they changed it, and which records were affected.">
    <Pages<Page<Audit>> api={api} url={`${path}/audit-events`}>
      {({ items }) => <Table headings={["Recorded at", "Action", "Resource", "Details"]} rows={items.map((event) => ({
        id: event.id, cells: [displayDateTime(event.created_at), event.action, auditResource(api, path, event),
          <button type="button" className="secondary" onClick={() => setSelected(event)}>Details</button>],
      }))} />}
    </Pages>
    {selected && <div className="subpanel">
      <h3>Audit event details</h3>
      <DetailList entries={[["Resource", auditResource(api, path, selected)], ["Reason", selected.reason]]} />
      <details>
        <summary>Technical audit record</summary>
        <DetailList entries={[["Event ID", selected.id], ["Actor (subject)", selected.actor_id],
          ["Request ID", selected.request_id], ["Resource ID", selected.resource_id], ["Transaction ID", selected.transaction_id]]} />
        <pre>{JSON.stringify(selected.changes, null, 2)}</pre>
      </details>
      <button type="button" className="secondary" onClick={() => setSelected(null)}>Close details</button>
    </div>}
  </Panel>;
}
