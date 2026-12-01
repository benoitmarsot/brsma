// Author: benoitmarsot

import { useState } from "react";
import type { FormEvent } from "react";
import type { Api, Page } from "./api";
import { formatDecimal, usd } from "./financial-format";
import { RecordLabel, dateTime } from "./record-labels";
import { DetailList, Field, Pages, Panel, Read, Table, formValues, useWrite } from "./ui";

type Summary = { id: string; created_at: string; state: string; proposal_ids: string[] };
type Block = {
  id: string; symbol: string; side: "BUY" | "SELL"; limit_price: string; quantity_increment: string;
  orders: { id: string; account_id: string; sleeve_id: string; quantity: string; filled_quantity: string;
    remaining_lots: { lot_id: string; quantity: string }[] }[];
};
type Batch = Summary & { expires_at: string; history: { state: string; at: string }[]; blocks: Block[] };
type Fill = {
  id: string; block_id: string; quantity: string; unit_price: string; consideration: string; fees: string;
  trade_date: string; settle_date: string;
  allocations: { child_id: string; account_id: string; transaction_id: string; quantity: string; consideration: string; fees: string }[];
};
type Reconciliation = { status: "RECONCILED" | "MISMATCH"; fill_count: number; mismatched_fill_ids: string[] };
const path = "/orders";
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const units = "[0-9]{1,16}(\\.[0-9]{1,12})?";
const money = "[0-9]{1,20}(\\.[0-9]{1,8})?";
const statuses = new Map([
  ["CREATED", "Awaiting independent approval"], ["APPROVED", "Approved"], ["QUEUED", "Queued for local acknowledgement"],
  ["SUBMITTED", "Acknowledged"], ["PARTIALLY_FILLED", "Partially filled"], ["FILLED", "Filled"],
  ["REJECTED", "Rejected"], ["CANCEL_REQUESTED", "Cancellation requested"], ["CANCELLED", "Cancelled"],
]);
const status = (state: string) => statuses.get(state) ?? state;

export function PaperOrders({ api, scopes, proposalId }: { api: Api; scopes: ReadonlySet<string>; proposalId: string }) {
  const [selected, setSelected] = useState("");
  const [revision, setRevision] = useState(0);
  const [detailRevision, setDetailRevision] = useState(0);
  const [ids, setIds] = useState(proposalId);
  const [notice, setNotice] = useState("");
  const { write, pending, error } = useWrite(api);
  const proposalIds = ids.trim().split(/[\s,]+/).filter(Boolean);
  const valid = proposalIds.length > 0 && proposalIds.length <= 100 && proposalIds.every((id) => uuid.test(id))
    && new Set(proposalIds.map((id) => id.toLowerCase())).size === proposalIds.length;
  const canRead = scopes.has("orders:read");

  function changed(batchId: string, text: string) {
    setSelected(batchId);
    setNotice(text);
    setRevision((value) => value + 1);
  }
  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid) return;
    const result = await write<Batch>(`${path}/approvals`, { proposal_ids: proposalIds });
    if (result) changed(result.id, "Approval requested. A different user must approve these trades.");
  }

  return <>
    <Panel title="Paper orders" description="Local simulation only. No broker receives these orders. Simulated fills post to the paper ledger.">
      {notice && <p role="status">{notice}</p>}
      {scopes.has("orders:prepare") && <form onSubmit={prepare}><fieldset disabled={pending}>
        <Field label="Saved proposal IDs" help="Paste up to 100 proposal UUIDs from Rebalance, one per line. No hypothetical cash flows. Taxable accounts must be linked to a household and pass the tax checks.">
          {(id) => <textarea id={id} required value={ids} onChange={(event) => setIds(event.target.value)} />}
        </Field>
        <button type="submit" disabled={!valid}>{pending ? "Requesting…" : "Request independent approval"}</button>
      </fieldset></form>}
      {error && <p role="alert">{error}</p>}
    </Panel>
    {!canRead ? <p>Viewing order batches requires order read access.</p> : <>
      <Panel title="Batches">
        <Pages<Page<Summary>> key={revision} api={api} url={path}>
          {({ items }) => <Table headings={["Batch", "Created", "Status", "Action"]} rows={items.map((item) => ({
            id: item.id, cells: [<span className="wrap">{item.id}</span>, dateTime(item.created_at), status(item.state),
              <button type="button" className="secondary" aria-pressed={selected === item.id} onClick={() => {
                setSelected(item.id);
                setDetailRevision((value) => value + 1);
              }}>Review batch</button>],
          }))} />}
        </Pages>
      </Panel>
      {selected && <Read<Batch> key={`${revision}:${detailRevision}`} api={api} url={`${path}/${selected}`}>
        {(batch) => <BatchView api={api} scopes={scopes} batch={batch} onChanged={changed} />}
      </Read>}
    </>}
  </>;
}

function BatchView({ api, scopes, batch, onChanged }: {
  api: Api; scopes: ReadonlySet<string>; batch: Batch; onChanged: (id: string, text: string) => void;
}) {
  const { write, pending, error } = useWrite(api);
  const [selectedAction, setSelectedAction] = useState<"APPROVE" | "REJECT" | "SUBMIT" | "ACKNOWLEDGE" | "CANCEL">();
  type Action = NonNullable<typeof selectedAction>;
  const actions: { id: Action; label: string }[] = [];
  if (batch.state === "CREATED" && scopes.has("orders:approve")) {
    actions.push({ id: "APPROVE", label: "Approve trades" }, { id: "REJECT", label: "Reject batch" });
  }
  if (scopes.has("orders:submit")) {
    if (batch.state === "APPROVED") actions.push({ id: "SUBMIT", label: "Submit to local queue" });
    if (batch.state === "QUEUED") actions.push({ id: "ACKNOWLEDGE", label: "Acknowledge in simulator" });
    if (["CREATED", "APPROVED", "QUEUED", "SUBMITTED", "PARTIALLY_FILLED"].includes(batch.state)) {
      actions.push({ id: "CANCEL", label: "Cancel remaining orders" });
    }
  }
  const batchPath = `${path}/${batch.id}`;
  async function confirm(action: Action) {
    const result = action === "SUBMIT"
      ? await write<Batch>(`${path}/batch`, { proposal_ids: batch.proposal_ids })
      : await write<Batch>(`${batchPath}/actions`, { action });
    if (result) onChanged(result.id, status(result.state));
  }
  return <>
    <Panel title="Paper batch details">
      <DetailList entries={[
        ["Batch ID", <span className="wrap">{batch.id}</span>],
        ["Status", status(batch.state)], ["Approval and submission deadline", dateTime(batch.expires_at)],
        ["Proposal IDs", <ul>{batch.proposal_ids.map((id) => <li key={id} className="wrap">{id}</li>)}</ul>],
      ]} />
      {batch.blocks.map((block) => <details className="subpanel" key={block.id} open>
        <summary>{block.side} {block.symbol} · limit {usd(block.limit_price)}</summary>
        <DetailList entries={[["Block ID", <span className="wrap">{block.id}</span>], ["Quantity increment", formatDecimal(block.quantity_increment)]]} />
        <Table headings={["Account", "Sleeve", "Approved", "Filled", "Remaining lots"]} rows={block.orders.map((child) => ({
          id: child.id, cells: [
            <RecordLabel api={api} kind="account" id={child.account_id} />,
            <RecordLabel api={api} kind="sleeve" id={child.sleeve_id} accountPath={`/accounts/${child.account_id}`} />,
            formatDecimal(child.quantity), formatDecimal(child.filled_quantity),
            child.remaining_lots.length ? <details><summary>{child.remaining_lots.length} lots</summary><ul>
              {child.remaining_lots.map((lot) => <li key={lot.lot_id} className="wrap">{lot.lot_id}: {formatDecimal(lot.quantity)}</li>)}
            </ul></details> : null,
          ],
        }))} />
      </details>)}
      {actions.length > 0 && <div className="actions">{actions.map((action) => <button key={action.id} type="button"
        className="secondary" disabled={pending} aria-pressed={selectedAction === action.id}
        onClick={() => setSelectedAction(action.id)}>{action.label}</button>)}</div>}
      {selectedAction && <div className="subpanel">
        <p>Confirm: {actions.find((action) => action.id === selectedAction)?.label}. No broker will be contacted.</p>
        <div className="actions">
          <button type="button" disabled={pending} onClick={() => void confirm(selectedAction)}>Confirm paper action</button>
          <button type="button" className="secondary" disabled={pending} onClick={() => setSelectedAction(undefined)}>Go back</button>
        </div>
      </div>}
      {error && <p role="alert">{error}</p>}
      <details><summary>State history</summary><ul>{batch.history.map((item, index) =>
        <li key={`${item.at}:${index}`}>{status(item.state)} — {dateTime(item.at)}</li>)}</ul></details>
    </Panel>
    {["SUBMITTED", "PARTIALLY_FILLED"].includes(batch.state) && scopes.has("orders:simulate") &&
      <FillForm api={api} batch={batch} onSaved={() => onChanged(batch.id, "Simulated fill posted and reconciled.")} />}
    <Panel title="Fills and reconciliation" description="Settlement dates use the next weekday. This is not a custodian statement.">
      <Read<Reconciliation> api={api} url={`${batchPath}/reconciliation`}>
        {(result) => <p role={result.status === "MISMATCH" ? "alert" : "status"}>
          {result.status === "MISMATCH" ? `Mismatch: ${result.mismatched_fill_ids.join(", ")}` :
            `${result.fill_count} fill(s) matched to ledger postings.`}
        </p>}
      </Read>
      <Pages<Page<Fill>> api={api} url={`${batchPath}/fills`}>
        {({ items }) => <Table headings={["Fill", "Trade", "Trade date", "Settlement", "Quantity", "Price", "Gross", "Fees", "Allocations"]}
          rows={items.map((fill) => ({
            id: fill.id, cells: [
              <span className="wrap">{fill.id}</span>,
              batch.blocks.filter((block) => block.id === fill.block_id).map((block) => `${block.side} ${block.symbol}`).join(""),
              fill.trade_date, fill.settle_date, formatDecimal(fill.quantity),
              formatDecimal(fill.unit_price), formatDecimal(fill.consideration), formatDecimal(fill.fees),
              <details><summary>{fill.allocations.length} allocations</summary><ul>{fill.allocations.map((item) =>
                <li key={item.child_id} className="wrap">
                  <RecordLabel api={api} kind="account" id={item.account_id} />: {formatDecimal(item.quantity)} units, {usd(item.consideration)},
                  {" "}{formatDecimal(item.fees)} fee · ledger transaction {item.transaction_id}
                </li>)}</ul></details>,
            ],
          }))} />}
      </Pages>
    </Panel>
  </>;
}

function FillForm({ api, batch, onSaved }: { api: Api; batch: Batch; onSaved: () => void }) {
  const { write, pending, error } = useWrite(api);
  const [eventId] = useState(() => crypto.randomUUID());
  const [blockId, setBlockId] = useState("");
  const open = batch.blocks.filter((block) => block.orders.some((child) => child.filled_quantity !== child.quantity));
  async function submit(event: FormEvent<HTMLFormElement>) {
    const body = formValues(event);
    const result = await write<Fill>(`${path}/${batch.id}/fills`, {
      id: eventId, block_id: blockId, quantity: body.quantity, unit_price: body.unit_price, fees: body.fees || "0",
    });
    if (result) onSaved();
  }
  return <Panel title="Record a simulated fill" description="This posts a paper ledger transaction for each allocated child.">
    <form onSubmit={submit}><fieldset disabled={pending}>
      <Field label="Unfilled order block">{(id) => <select id={id} required value={blockId}
        onChange={(event) => setBlockId(event.target.value)}>
        <option value="">Choose a block</option>
        {open.map((block) => <option key={block.id} value={block.id}>
          {block.side} {block.symbol} · limit {formatDecimal(block.limit_price)}
        </option>)}
      </select>}</Field>
      <Field label="Fill quantity">{(id) => <input id={id} name="quantity" required pattern={units} inputMode="decimal" />}</Field>
      <Field label="Fill unit price (USD)">{(id) => <input id={id} name="unit_price" required pattern={units} inputMode="decimal" />}</Field>
      <Field label="Total fill fees (USD)">{(id) => <input id={id} name="fees" pattern={money} inputMode="decimal" defaultValue="0" />}</Field>
      <Field label="Confirm paper ledger posting">{(id) => <input id={id} type="checkbox" required />}</Field>
      <button type="submit">Post simulated fill</button>
      {error && <p role="alert">{error}</p>}
    </fieldset></form>
  </Panel>;
}
