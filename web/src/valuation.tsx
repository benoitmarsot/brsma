import { useState } from "react";
import type { FormEvent } from "react";
import type { Api, Page } from "./api";
import { assignmentName } from "./portfolio-config";
import type { Assignment } from "./portfolio-config";
import { RecordLabel, dateTime } from "./record-labels";
import { DetailList, Field, Pages, Panel, Read, Table, useWrite } from "./ui";

type Asset = {
  security_id: string | null; symbol: string | null; quantity: string | null; asset_value: string;
  actual_weight: string | null; master_target_weight: string | null; effective_target_weight: string | null;
  drift: string | null; effective_drift: string | null; tolerance: string | null;
  outside_tolerance: boolean | null; outside_effective_tolerance: boolean | null;
  unmodeled_holding: boolean; restriction_ids: string[];
};
type SleeveDrift = {
  sleeve_id: string; sleeve_name: string; assignment: Assignment | null; nav: string;
  status: "CALCULATED" | "NOT_CALCULABLE" | "UNASSIGNED_MODEL"; assets: Asset[]; warnings: string[];
};
type Drift = {
  account_id: string; nav: string; ledger_version: number; account_version: number; sleeves: SleeveDrift[];
  active_restrictions: { id: string; type: string; value: string }[];
  snapshot: { snapshot_id: string; source: string; retrieved_at: string; max_age_seconds: number;
    prices: { security_id: string; price: string; as_of: string }[] };
};
type Lot = {
  lot_id: string; quantity: string; estimated_basis: string; estimated_proceeds: string; estimated_gain_loss: string;
};
type Order = {
  side: "BUY" | "SELL"; security_id: string; quantity: string; price: string;
  estimated_value: string; estimated_gain_loss: string | null; selected_lots: Lot[];
};
type Proposal = {
  id: string; created_at: string; expires_at: string; lot_method: string; requested_net_cash_flow: string;
  current: Drift; security_metadata: { id: string; symbol: string }[]; estimated_gain_loss: string;
  warnings: string[]; not_evaluated: string[]; requires_posted_flow_and_fresh_preview: boolean;
  sleeves: { sleeve_id: string; cash_flow: string; post_flow_nav: string; minimum_cash: string | null; residual_cash: string;
    orders: Order[]; constraints: { security_id: string; code: string }[]; residual: SleeveDrift }[];
};
type BatchResult =
  | { account_id: string; status: "SUCCEEDED"; proposal: Proposal }
  | { account_id: string; status: "FAILED"; code: string; detail: string; http_status: number };
type AccountChoice = { id: string; name: string; status: string };

const label = (code: string) => (labels[code] ?? code.toLowerCase().replaceAll("_", " ")).replace(/^./, (c) => c.toUpperCase());
const labels: Record<string, string> = {
  NOT_CALCULABLE: "Zero NAV — weights unavailable", UNASSIGNED_MODEL: "No pinned model",
  ALL_NONCASH_TARGETS_RESTRICTED: "All noncash targets are restricted; the permitted target is cash",
  RESIDUAL_DRIFT: "Residual drift is outside tolerance", PRICE_STALE: "Stale price",
  ALPACA_IEX_LATEST_TRADE: "Alpaca IEX latest trade", ESG_TAG: "ESG tag",
};
const percent = (weight: string | null) => weight === null ? null :
  Number(weight).toLocaleString(undefined, { style: "percent", maximumFractionDigits: 6 });
const usd = (amount: string | null) => amount === null ? null : `${amount.replace(/(\.\d{2}\d*?)0+$/, "$1")} USD`;
const cashFlowPattern = "-?[0-9]{1,20}(\\.[0-9]{1,8})?";
const uuidPattern = "[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}";

function Warnings({ items }: { items: string[] }) {
  return items.length > 0 && <ul>{items.map((item) => <li key={item}>{label(item)}</li>)}</ul>;
}

function PriceDetails({ drift, symbol }: { drift: Drift; symbol?: (id: string) => string }) {
  const { snapshot } = drift;
  const names = new Map(drift.sleeves.flatMap((sleeve) =>
    sleeve.assets.flatMap((asset) => asset.security_id && asset.symbol ? [[asset.security_id, asset.symbol] as const] : [])));
  return <details>
    <summary>Price snapshot and timestamps</summary>
    <DetailList entries={[
      ["Snapshot ID", <span className="wrap">{snapshot.snapshot_id}</span>],
      ["Source", label(snapshot.source)], ["Retrieved", dateTime(snapshot.retrieved_at)],
      ["Maximum quote age", `${snapshot.max_age_seconds.toLocaleString()} seconds`],
    ]} />
    <Table headings={["Security", "Unit price", "Last trade"]} rows={snapshot.prices.map((price) => ({
      id: price.security_id, cells: [symbol?.(price.security_id) ?? names.get(price.security_id) ?? price.security_id,
        usd(price.price), dateTime(price.as_of)],
    }))} />
  </details>;
}

function SleeveWeights({ sleeve }: { sleeve: SleeveDrift }) {
  return <>
    <DetailList entries={[["Status", label(sleeve.status)], ["NAV", usd(sleeve.nav)],
      ["Pinned model", sleeve.assignment ? <span className="wrap">{assignmentName(sleeve.assignment)}</span> : "None"]]} />
    <Warnings items={sleeve.warnings} />
    <Table headings={["Asset", "Quantity", "Value", "Actual", "Master target", "Master drift",
      "Effective target", "Effective drift", "Tolerance", "Notes"]}
      rows={sleeve.assets.map((asset) => ({ id: asset.security_id ?? "cash", cells: [
        asset.symbol ?? "Cash", asset.quantity, usd(asset.asset_value), percent(asset.actual_weight),
        percent(asset.master_target_weight), percent(asset.drift), percent(asset.effective_target_weight),
        percent(asset.effective_drift), percent(asset.tolerance),
        [asset.unmodeled_holding && "Unmodeled holding", asset.restriction_ids.length > 0 && "Buy restricted",
          asset.outside_tolerance && "Outside master tolerance",
          asset.outside_effective_tolerance && "Outside effective tolerance"].filter(Boolean).join("; ") || null,
      ] }))} />
  </>;
}

export function DriftWorkspace({ api, accountPath }: { api: Api; accountPath: string }) {
  const [revision, setRevision] = useState(0);
  return <Panel title="Valuation and drift" description="Compare current sleeve weights with each pinned model. Account NAV has no account-level target.">
    <button type="button" className="secondary" onClick={() => setRevision((value) => value + 1)}>Refresh valuation</button>
    <Read<Drift> api={api} url={`${accountPath}/drift`} revision={revision}>
      {(drift) => <>
        <DetailList entries={[["Account NAV", usd(drift.nav)], ["Ledger version", drift.ledger_version]]} />
        <PriceDetails drift={drift} />
        {drift.active_restrictions.length > 0 && <details>
          <summary>Active buy restrictions</summary>
          <ul>{drift.active_restrictions.map((item) => <li key={item.id}>
            {label(item.type)}: {item.type === "SECURITY"
              ? <RecordLabel api={api} kind="security" id={item.value} accountPath={accountPath} /> : item.value}
          </li>)}</ul>
        </details>}
        {drift.sleeves.map((sleeve) => <section key={sleeve.sleeve_id} className="subpanel">
          <h3>{sleeve.sleeve_name}</h3>
          <SleeveWeights sleeve={sleeve} />
        </section>)}
      </>}
    </Read>
  </Panel>;
}

export function RebalanceWorkspace({ api, canPreview, canReadLedger, sourceProposal, onRequestApproval }: {
  api: Api; canPreview: boolean; canReadLedger: boolean; sourceProposal: string;
  onRequestApproval: ((proposalId: string) => void) | undefined;
}) {
  const [selected, setSelected] = useState(sourceProposal);
  const [lookup, setLookup] = useState(sourceProposal);
  const [revision, setRevision] = useState(0);
  const [results, setResults] = useState<BatchResult[]>([]);
  function open(id: string) {
    setSelected(id);
    setLookup(id);
    setRevision((value) => value + 1);
  }
  const local = results.find((result) => result.status === "SUCCEEDED" && result.proposal.id === selected);
  if (!canReadLedger) return <Panel title="Rebalance previews"><p>Viewing previews requires ledger read access.</p></Panel>;
  return <>
    {canPreview && <BatchForm api={api} onResults={(rows) => { setResults(rows); setSelected(""); setLookup(""); }} />}
    {results.length > 0 && <Panel title="Batch results" description="Accounts are calculated independently. No cash or orders were posted.">
      <Table headings={["Account", "Status", "Details"]} rows={results.map((result) => ({
        id: result.account_id, cells: [
          <RecordLabel api={api} kind="account" id={result.account_id} />, label(result.status),
          result.status === "SUCCEEDED"
            ? <button type="button" className="secondary" onClick={() => open(result.proposal.id)}>View proposal</button>
            : <span>{label(result.code)}: {result.detail}</span>,
        ],
      }))} />
    </Panel>}
    <Panel title="Saved proposals" description="Open a proposal you created from the workspace, assistant, or MCP.">
      <form onSubmit={(event) => { event.preventDefault(); open(lookup.trim()); }}>
        <Field label="Proposal UUID">{(id) => <input id={id} pattern={uuidPattern} required value={lookup}
          onChange={(event) => setLookup(event.target.value)} />}</Field>
        <button type="submit" className="secondary">Open proposal</button>
      </form>
    </Panel>
    {selected && (local?.status === "SUCCEEDED" ? <ProposalView api={api} proposal={local.proposal} onRequestApproval={onRequestApproval} /> :
      <Read<Proposal> api={api} url={`/rebalance/proposals/${encodeURIComponent(selected)}`} revision={revision}>
        {(proposal) => <ProposalView api={api} proposal={proposal} onRequestApproval={onRequestApproval} />}
      </Read>)}
  </>;
}

function BatchForm({ api, onResults }: { api: Api; onResults: (rows: BatchResult[]) => void }) {
  const [accounts, setAccounts] = useState<{ id: string; name: string; flow: string }[]>([]);
  const { write, pending, error } = useWrite(api);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const lot_method = new FormData(event.currentTarget).get("lot_method");
    const result = await write<{ results: BatchResult[] }>("/rebalance/preview", {
      account_ids: accounts.map((account) => account.id),
      lot_method,
      net_cash_flows: Object.fromEntries(accounts.filter((account) => account.flow).map((account) => [account.id, account.flow])),
    });
    if (result) onResults(result.results);
  }
  return <Panel title="Rebalance preview" description="Simulate up to 100 accounts. Cash flows are hypothetical, and proposed trades are not orders.">
    <form onSubmit={submit}><fieldset disabled={pending}>
      <Pages<Page<AccountChoice>> api={api} url="/accounts" loadOptions showRefresh={false}>
        {({ items }) => <Field label="Add account" help="Select an active account to add it to the batch.">
          {(id) => <select id={id} value="" disabled={accounts.length === 100} onChange={(event) => {
            const choice = items.find((item) => item.id === event.target.value);
            if (choice) setAccounts((rows) => [...rows, { id: choice.id, name: choice.name, flow: "" }]);
          }}>
            <option value="">Choose an active account</option>
            {items.filter((item) => item.status === "ACTIVE" && !accounts.some((account) => account.id === item.id))
              .map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>}
        </Field>}
      </Pages>
      {accounts.length === 100 && <p role="status">This batch has the maximum of 100 accounts.</p>}
      {accounts.map((account) => <fieldset key={account.id} className="subpanel">
        <legend>{account.name}</legend>
        <Field label="Simulated cash flow (USD)" help="Positive to deposit; negative to withdraw. Leave blank for no flow.">
          {(id) => <input id={id} inputMode="decimal" pattern={cashFlowPattern} placeholder="0.00" value={account.flow}
            onChange={(event) => setAccounts((rows) => rows.map((row) =>
              row.id === account.id ? { ...row, flow: event.target.value } : row))} />}
        </Field>
        <button type="button" className="secondary"
          onClick={() => setAccounts((rows) => rows.filter((row) => row.id !== account.id))}>Remove account</button>
      </fieldset>)}
      <Field label="Sell lot method">{(id) => <select id={id} name="lot_method" required defaultValue="FIFO">
        <option value="FIFO">FIFO — first in, first out</option>
        <option value="LIFO">LIFO — last in, first out</option>
        <option value="HIFO">HIFO — highest basis first</option>
      </select>}</Field>
      <button type="submit" disabled={!accounts.length}>{pending ? "Calculating…" : "Run preview"}</button>
    </fieldset></form>
    {error && <p role="alert">{error}</p>}
  </Panel>;
}

function ProposalView({ api, proposal, onRequestApproval }: {
  api: Api; proposal: Proposal; onRequestApproval: ((proposalId: string) => void) | undefined;
}) {
  const names = new Map(proposal.security_metadata.map((item) => [item.id, item.symbol]));
  const symbol = (id: string) => names.get(id) ?? id;
  const expired = Date.parse(proposal.expires_at) <= Date.now();
  return <Panel title="Saved rebalance proposal" description="This preview is not an order. Local paper execution requires independent approval.">
    <DetailList entries={[
      ["Account", <RecordLabel api={api} kind="account" id={proposal.current.account_id} />],
      ["Proposal ID", <span className="wrap">{proposal.id}</span>],
      ["Created", dateTime(proposal.created_at)], ["Expires", `${dateTime(proposal.expires_at)}${expired ? " (expired)" : ""}`],
      ["Pre-flow NAV", usd(proposal.current.nav)], ["Ledger version", proposal.current.ledger_version],
      ["Sell lot method", proposal.lot_method], ["Requested cash flow", usd(proposal.requested_net_cash_flow)],
      ["Estimated gain / loss", usd(proposal.estimated_gain_loss)],
      ["Not evaluated", proposal.not_evaluated.map(label).join(", ")],
    ]} />
    {proposal.requires_posted_flow_and_fresh_preview &&
      <p>The cash flow was not posted. A real cash event and a fresh proposal are required before any future execution.</p>}
    {onRequestApproval && !expired && !proposal.requires_posted_flow_and_fresh_preview &&
      proposal.sleeves.some((sleeve) => sleeve.orders.length > 0) &&
      <button type="button" className="secondary" onClick={() => onRequestApproval(proposal.id)}>Review for paper approval</button>}
    <Warnings items={proposal.warnings} />
    <PriceDetails drift={proposal.current} symbol={symbol} />
    {proposal.sleeves.map((sleeve) => <section key={sleeve.sleeve_id} className="subpanel">
      <h3>{sleeve.residual.sleeve_name}</h3>
      <DetailList entries={[["Simulated flow", usd(sleeve.cash_flow)], ["Post-flow NAV", usd(sleeve.post_flow_nav)],
        ["Cash floor", usd(sleeve.minimum_cash)], ["Residual cash", usd(sleeve.residual_cash)]]} />
      <Table headings={["Trade", "Security", "Quantity", "Price", "Estimated value", "Estimated gain / loss", "Lots"]}
        rows={sleeve.orders.map((order) => ({ id: `${order.side}:${order.security_id}`, cells: [
          label(order.side), symbol(order.security_id), order.quantity, usd(order.price), usd(order.estimated_value),
          usd(order.estimated_gain_loss), order.selected_lots.length ? <details>
            <summary>{order.selected_lots.length} selected</summary>
            <ul>{order.selected_lots.map((lot) => <li key={lot.lot_id}>
              <span className="wrap">{lot.lot_id}</span>
              {`: sell ${lot.quantity} · basis ${usd(lot.estimated_basis)} · proceeds ${usd(lot.estimated_proceeds)} · gain/loss ${usd(lot.estimated_gain_loss)}`}
            </li>)}</ul>
          </details> : null,
        ] }))} />
      {sleeve.constraints.length > 0 && <ul aria-label="Unresolved constraints">
        {sleeve.constraints.map((item) => <li key={`${item.security_id}:${item.code}`}>
          {symbol(item.security_id)}: {label(item.code)}
        </li>)}
      </ul>}
      <details>
        <summary>Residual drift</summary>
        <SleeveWeights sleeve={sleeve.residual} />
      </details>
    </section>)}
  </Panel>;
}
