// Author: benoitmarsot

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import type { Api, Page } from "./api";
import { Ledger } from "./ledger";
import { PaperOrders } from "./paper-orders";
import { AssignmentsWorkspace, ModelsWorkspace, RestrictionsWorkspace } from "./portfolio-config";
import { RecordLabel } from "./record-labels";
import { SecuritiesWorkspace } from "./security-catalog";
import { DetailList, Field, FormActions, Help, Pages, Panel, Table, demoSuffix, formValues, message, useWrite } from "./ui";
import { DriftWorkspace, RebalanceWorkspace } from "./valuation";

type Status = "ACTIVE" | "ARCHIVED";
type Named = { id: string; name: string; status: Status; version: number };
type Account = Named & {
  tax_status: "TAXABLE" | "IRA";
  household_id: string | null;
  external_reference: string | null;
  base_currency: "USD";
  ledger_version: number;
};
export type Sleeve = Named & { is_default: boolean };
type AccountTab = "Sleeves" | "Transactions" | "Holdings" | "Tax lots" | "Audit" | "Assignments" | "Restrictions" | "Drift";
const sections = ["Accounts", "Households", "Securities", "Models", "Rebalance", "Orders"] as const;

export function PhaseOne({ api, sourceAccount, sourceProposal, onAccountChange, canWrite, canReadLedger, canWriteLedger, scopes }: {
  api: Api;
  sourceAccount: { id: string } | null;
  sourceProposal: { id: string } | null;
  onAccountChange: (id: string | null) => void;
  canWrite: boolean;
  canReadLedger: boolean;
  canWriteLedger: boolean;
  scopes: ReadonlySet<string>;
}) {
  const [section, setSection] = useState<typeof sections[number]>("Accounts");
  const [account, setAccount] = useState<Account | null>(null);
  const [sourceError, setSourceError] = useState("");
  const [openedProposal, setOpenedProposal] = useState({ id: "", revision: 0 });
  const [proposalForOrders, setProposalForOrders] = useState("");
  const selectedId = section === "Accounts" ? account?.id ?? null : null;

  useEffect(() => onAccountChange(selectedId), [selectedId, onAccountChange]);
  useEffect(() => {
    if (!sourceProposal) return;
    setSection("Rebalance");
    setOpenedProposal((previous) => ({ id: sourceProposal.id, revision: previous.revision + 1 }));
  }, [sourceProposal]);
  useEffect(() => {
    if (!sourceAccount) return;
    const request = new AbortController();
    setSourceError("");
    api<Account>(`/accounts/${encodeURIComponent(sourceAccount.id)}`, { signal: request.signal }).then(
      (opened) => {
        if (request.signal.aborted) return;
        setSection("Accounts");
        setAccount(opened);
      },
      (failure: unknown) => {
        if (!request.signal.aborted) setSourceError(message(failure));
      },
    );
    return () => request.abort();
  }, [api, sourceAccount]);
  return (
    <>
      <nav className="tab-strip folder-tabs" aria-label="Workspace sections">
        {sections.map((name) => <button key={name} type="button" aria-pressed={section === name}
          onClick={() => {
            setSection(name); setAccount(null); setSourceError("");
            if (name === "Orders" && section !== name) setProposalForOrders("");
            if (name === "Rebalance" && section !== name) setOpenedProposal({ id: "", revision: 0 });
          }}>{name}</button>)}
      </nav>
      <div className="folder-tab-content">
        {sourceError && <p role="alert">{sourceError}</p>}
        {section === "Households" && <Households api={api} />}
        {section === "Securities" && <SecuritiesWorkspace api={api} canRead={canReadLedger} canWrite={canWriteLedger} />}
        {section === "Models" && <ModelsWorkspace api={api} canWrite={canWrite} canReadLedger={canReadLedger}
          canWriteLedger={canWriteLedger} />}
        {section === "Rebalance" && <RebalanceWorkspace key={openedProposal.revision} api={api}
          canPreview={canWrite && canReadLedger} canReadLedger={canReadLedger} sourceProposal={openedProposal.id}
          onRequestApproval={scopes.has("orders:prepare") ? (id) => {
            setProposalForOrders(id); setSection("Orders");
          } : undefined} />}
        {section === "Orders" && <PaperOrders api={api} scopes={scopes} proposalId={proposalForOrders} />}
        {section === "Accounts" && (account ?
          <AccountWorkspace key={account.id} api={api} account={account} canWrite={canWrite} canReadLedger={canReadLedger}
            onSaved={(saved) => setAccount((current) => current?.id === saved.id ? saved : current)} onBack={() => setAccount(null)} />
          : <Accounts api={api} onOpen={setAccount} />)}
      </div>
    </>
  );
}

function Accounts({ api, onOpen }: { api: Api; onOpen: (account: Account) => void }) {
  return (
    <div className="split">
      <Panel title="Accounts" description="Open an account to see its sleeves, transactions, positions, and audit history.">
        <Pages<Page<Account>> api={api} url="/accounts">
          {({ items }) => <Table headings={["Account", "Tax status", "Status", "Action"]} rows={items.map((account) => ({
            id: account.id, cells: [account.name, account.tax_status, account.status,
              <button type="button" className="secondary" aria-label={`Open ${account.name}`} onClick={() => onOpen(account)}>Open</button>],
          }))} />}
        </Pages>
      </Panel>
      <AccountForm api={api} onSaved={onOpen} />
    </div>
  );
}

function AccountForm({ api, account, onSaved, onRefresh }: {
  api: Api; account?: Account; onSaved: (account: Account) => void; onRefresh?: () => void;
}) {
  const [name, setName] = useState(account?.name ?? "");
  const [taxStatus, setTaxStatus] = useState(account?.tax_status ?? "TAXABLE");
  const [household, setHousehold] = useState(account?.household_id ?? "");
  const [reference, setReference] = useState(account?.external_reference ?? "");
  const { write, pending, error } = useWrite(api);
  const path = account ? `/accounts/${account.id}` : "/accounts";
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    const result = await write<Account>(path, {
      name: values.name,
      tax_status: taxStatus,
      household_id: household || null,
      external_reference: reference.trim() || null,
    }, account?.version);
    if (result) onSaved(result);
  }
  async function archive() {
    if (!account || !window.confirm(`Archive ${account.name}? Its history will remain visible.`)) return;
    const result = await write<Account>(path, { status: "ARCHIVED" }, account.version);
    if (result) onSaved(result);
  }
  return (
    <Panel title={account ? "Edit account" : "Create account"} description={account
      ? "Update the account profile without changing its holdings or cash."
      : "Open a USD account with zero cash and an automatically created default sleeve."}>
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          <Field label="Account name" help="A display name for this account, up to 200 characters.">
            {(id) => <input id={id} name="name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />}
          </Field>
          <Field label="Tax status" help="Taxable accounts classify holding periods. IRA disposals track gain or loss but are not classified for tax purposes. Tax status is locked after ledger activity.">
            {(id) => <select id={id} value={taxStatus} disabled={Boolean(account?.ledger_version)} onChange={(e) => setTaxStatus(e.target.value === "IRA" ? "IRA" : "TAXABLE")}>
              <option value="TAXABLE">Taxable</option><option value="IRA">IRA</option>
            </select>}
          </Field>
          <Field label="External reference (optional)" help="A unique identifier from another system, such as a custodian reference. Leave blank if you do not have one.">
            {(id) => <input id={id} value={reference} onChange={(e) => setReference(e.target.value)} maxLength={100} />}
          </Field>
          <div className="subpanel">
            <p className="muted">Link to an existing household, or leave this account ungrouped.</p>
            {household && <div className="actions"><span className="wrap">Linked household: <RecordLabel api={api} kind="household" id={household} /></span><button type="button" className="secondary" onClick={() => setHousehold("")}>Unlink</button></div>}
            <Pages<Page<Named>> api={api} url="/households" loadOptions showRefresh={false}>
              {({ items }) => <Field label="Household (optional)" help="Only active households can be newly linked.">
                {(id) => <select id={id} value={household} onChange={(e) => setHousehold(e.target.value)}>
                  <option value="">No household</option>
                  {household && !items.some((item) => item.id === household && item.status === "ACTIVE")
                    && <option value={household}>Keep linked household</option>}
                  {items.filter(({ status }) => status === "ACTIVE").map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </select>}
              </Field>}
            </Pages>
          </div>
          <FormActions submit={account ? "Save account" : "Create account"} demo={() => {
            const suffix = demoSuffix();
            setName(`Demo Portfolio ${suffix}`); setReference(`DEMO-${suffix}`);
            if (!account?.ledger_version) setTaxStatus("TAXABLE");
          }} />
          {account && <div className="actions">
            <button type="button" className="danger" onClick={archive}>Archive account</button>
            <Help label="Archive account">Archiving keeps all history. Cash and positions in every sleeve must be zero.</Help>
            <button type="button" className="secondary" onClick={onRefresh}>Reload account</button>
          </div>}
        </fieldset>
        {error && <p role="alert">{error}</p>}
      </form>
    </Panel>
  );
}

function NamedForm({ api, path, kind, item, onSaved, onCancel, defaultSleeve = false }: {
  api: Api; path: string; kind: "household" | "sleeve"; item?: Named;
  onSaved: (item: Named) => void; onCancel: () => void; defaultSleeve?: boolean;
}) {
  const [name, setName] = useState(item?.name ?? "");
  const { write, pending, error } = useWrite(api);
  const endpoint = item ? `${path}/${item.id}` : path;
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    const result = await write<Named>(endpoint, { name: values.name }, item?.version);
    if (result) onSaved(result);
  }
  async function archive() {
    if (!item || !window.confirm(`Archive ${item.name}? Its history will remain visible.`)) return;
    const result = await write<Named>(endpoint, { status: "ARCHIVED" }, item.version);
    if (result) onSaved(result);
  }
  return (
    <Panel title={`${item ? "Edit" : "Create"} ${kind}`} description={kind === "household"
      ? "A household groups accounts. It does not merge their cash, holdings, or tax lots."
      : "A sleeve keeps its own cash and positions within this account. The default sleeve is created for you."}>
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          <Field label={kind === "household" ? "Household name" : "Sleeve name"} help="Enter a recognizable display name (up to 200 characters).">
            {(id) => <input id={id} name="name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />}
          </Field>
          <FormActions submit={item ? `Save ${kind}` : `Create ${kind}`} demo={() => setName(`Demo ${kind} ${demoSuffix()}`)} />
          {item && <div className="actions">
            <button type="button" className="secondary" onClick={onCancel}>Cancel edit</button>
            <button type="button" className="danger" disabled={defaultSleeve} onClick={archive}>Archive {kind}</button>
            <Help label={`Archive ${kind}`}>{kind === "household"
              ? "Move or archive active accounts before archiving their household."
              : "Only a nondefault sleeve with zero cash and no positions can be archived."}</Help>
          </div>}
        </fieldset>
        {error && <p role="alert">{error}</p>}
      </form>
    </Panel>
  );
}

function NamedWorkspace({ api, kind, account }: { api: Api; kind: "household" | "sleeve"; account?: Account }) {
  const [item, setItem] = useState<Sleeve | Named | null>(null);
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const path = account ? `/accounts/${account.id}/sleeves` : "/households";
  const canEdit = account?.status !== "ARCHIVED";
  return (
    <div className="split">
      <Panel title={account ? "Sleeves" : "Households"} description={account
        ? "Review the separate portfolios inside this account. Use the default sleeve when no other sleeve applies."
        : "Group related accounts under one household. Each account still has its own ledger."}>
        {notice && <p role="status">{notice}</p>}
        <Pages<Page<Named | Sleeve>> key={revision} api={api} url={path}>
          {({ items }) => <Table headings={account ? ["Name", "Status", "Default", "Action"] : ["Name", "Status", "Action"]} rows={items.map((row) => ({
            id: row.id, cells: [row.name, row.status, ...(account ? ["is_default" in row && row.is_default ? "Yes" : "No"] : []),
              canEdit && row.status === "ACTIVE" ? <button type="button" className="secondary" aria-label={`Edit ${row.name}`} onClick={() => setItem(row)}>Edit</button> : null],
          }))} />}
        </Pages>
      </Panel>
      {canEdit && <NamedForm key={`${item?.id ?? "new"}:${item?.version ?? revision}`} api={api} path={path} kind={kind}
        {...(item ? { item } : {})} defaultSleeve={item !== null && "is_default" in item && item.is_default}
        onCancel={() => setItem(null)} onSaved={(saved) => {
          setNotice(`${saved.name} ${saved.status === "ARCHIVED" ? "archived" : "saved"}.`);
          setRevision(revision + 1);
          setItem(null);
        }} />}
    </div>
  );
}

function Households({ api }: { api: Api }) {
  return <NamedWorkspace api={api} kind="household" />;
}

const accountTabs: AccountTab[] = ["Sleeves", "Transactions", "Holdings", "Tax lots", "Audit", "Assignments", "Restrictions", "Drift"];

function AccountWorkspace({ api, account, onSaved, onBack, canWrite, canReadLedger }: {
  api: Api; account: Account; onSaved: (value: Account) => void; onBack: () => void;
  canWrite: boolean; canReadLedger: boolean;
}) {
  const [tab, setTab] = useState<AccountTab>("Sleeves");
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const accountPath = `/accounts/${account.id}`;
  const canConfigure = canWrite && account.status === "ACTIVE";
  async function reload() {
    setError(""); setLoading(true);
    try {
      onSaved(await api<Account>(`/accounts/${account.id}`));
      setRevision(revision + 1);
      setNotice("Account details refreshed.");
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to reload the account.");
    } finally {
      setLoading(false);
    }
  }
  return (
    <>
      <Panel title={account.name} description="Manage the account profile and review its book of record.">
        <DetailList entries={[["Status", account.status], ["Tax status", account.tax_status], ["Base currency", account.base_currency],
          ["Household", account.household_id ? <RecordLabel api={api} kind="household" id={account.household_id} /> : "No household"],
          ["External reference", account.external_reference]]} />
        <div className="actions">
          <button type="button" className="secondary" onClick={onBack}>Back to accounts</button>
          {account.status === "ACTIVE" && <button type="button" className="secondary" aria-pressed={editing} onClick={() => setEditing(!editing)}>
            {editing ? "Close editor" : "Edit account"}
          </button>}
        </div>
        {notice && <p role="status">{notice}</p>}
        {loading && <p role="status">Reloading account...</p>}
        {error && <p role="alert">{error}</p>}
      </Panel>
      {editing && account.status === "ACTIVE" && <AccountForm key={`${account.version}:${revision}`} api={api} account={account}
        onSaved={(saved) => { onSaved(saved); setEditing(false); setNotice(`Account ${saved.status === "ARCHIVED" ? "archived" : "saved"}.`); }}
        onRefresh={reload} />}
      <div className="account-tab-group">
        <nav className="tab-strip folder-tabs account-tabs" aria-label="Account sections">
          {accountTabs.map((name) => <button key={name} type="button" aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}
        </nav>
        <div className="folder-tab-content">
          {tab === "Sleeves" ? <NamedWorkspace api={api} kind="sleeve" account={account} /> :
            tab === "Assignments" ? <AssignmentsWorkspace api={api} accountPath={accountPath} canWrite={canConfigure} /> :
            tab === "Restrictions" ? <RestrictionsWorkspace api={api} accountPath={accountPath}
              canWrite={canConfigure} canReadLedger={canReadLedger} /> :
            tab === "Drift" ? (canReadLedger ? <DriftWorkspace api={api} accountPath={accountPath} /> :
              <Panel title="Valuation and drift"><p>Viewing drift requires ledger read access.</p></Panel>) :
            <Ledger key={tab} api={api} accountId={account.id} canPost={account.status === "ACTIVE"} tab={tab} />}
        </div>
      </div>
    </>
  );
}
