// Author: benoitmarsot

import { useState } from "react";
import type { FormEvent } from "react";
import type { Api, Page } from "./api";
import { formatDecimal } from "./financial-format";
import type { Security } from "./record-labels";
import { Picker, RecordLabel, dateTime, securityLabel } from "./record-labels";
import { AlpacaImport } from "./security-catalog";
import { DetailList, Field, FormActions, Pages, Panel, Read, Table, formValues, useWrite } from "./ui";

type Named = { id: string; name: string; status: "ACTIVE" | "ARCHIVED" };
type Model = Named & { description: string | null; version: number };
type Allocation = { asset_type: "CASH" | "SECURITY"; security_id: string | null; target_weight: string; tolerance: string };
type Version = { id: string; version_number: number; state: "DRAFT" | "PUBLISHED"; version: number };
type VersionDetail = Version & { allocations: Allocation[] };
type Restriction = {
  id: string; version: number; type: "SECURITY" | "SECTOR" | "ESG_TAG"; value: string;
  reason: string | null; status: "ACTIVE" | "INACTIVE";
};
export type Assignment = {
  id: string; model_version_id: string; model_name: string | null; model_version_number: number | null;
  minimum_cash_amount: string; minimum_cash_weight: string; assigned_at: string; superseded_at: string | null;
};

const modelsPath = "/models";
const active = (item: Named) => item.status === "ACTIVE";
const named = (item: Named) => ({ id: item.id, label: item.name });
const cashAllocation: Allocation = { asset_type: "CASH", security_id: null, target_weight: "1", tolerance: "0" };
const weightPattern = "(0|1)(\\.[0-9]{1,12})?";
const moneyPattern = "[0-9]{1,20}(\\.[0-9]{1,8})?";
export const assignmentName = (item: Assignment) =>
  item.model_name && item.model_version_number !== null
    ? `${item.model_name} v${item.model_version_number}` : item.model_version_id;

function SecurityChoice({ api, url, onChange }: {
  api: Api; url: string; onChange: (id: string) => void;
}) {
  return <Picker<Security> api={api} url={url} name="security-picker" label="Registered security"
    help="Choose a security already registered in the ledger." empty="Choose a security"
    options={(items) => items.filter((item) => item.status === "ACTIVE")
      .map((item) => ({ id: item.id, label: securityLabel(item) }))} onChange={onChange} />;
}

export function ModelsWorkspace({ api, canWrite, canReadLedger, canWriteLedger }: {
  api: Api; canWrite: boolean; canReadLedger: boolean; canWriteLedger: boolean;
}) {
  const [selected, setSelected] = useState("");
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  function saved(model: Model) {
    setNotice(`${model.name} saved.`);
    setSelected(model.id);
    setRevision((value) => value + 1);
  }
  return <>
    <Panel title="Target models" description="Publish immutable target weights and tolerances, then pin a version to a sleeve.">
      {notice && <p role="status">{notice}</p>}
      <Pages<Page<Model>> key={revision} api={api} url={modelsPath}>
        {({ items }) => <Table headings={["Model", "Status", "Action"]} rows={items.map((item) => ({
          id: item.id, cells: [item.name, item.status, <button type="button" className="secondary"
            aria-pressed={selected === item.id} onClick={() => setSelected(item.id)}>Open {item.name}</button>],
        }))} />}
      </Pages>
    </Panel>
    {canWrite && !selected && <ModelForm api={api} onSaved={saved} />}
    {selected && <Read<Model> api={api} url={`${modelsPath}/${selected}`} revision={revision}>
      {(model) => <>
        <Panel title={model.name} description={model.description ?? "No model description."}>
          <DetailList entries={[["Status", model.status], ["Configuration version", model.version]]} />
          <button type="button" className="secondary" onClick={() => setSelected("")}>Close model</button>
        </Panel>
        {canWrite && <ModelForm key={`${model.id}:${model.version}`} api={api} model={model} onSaved={saved} />}
        <ModelVersions key={model.id} api={api} model={model} canWrite={canWrite && active(model)}
          canReadLedger={canReadLedger} canWriteLedger={canWriteLedger} />
      </>}
    </Read>}
  </>;
}

function ModelForm({ api, model, onSaved }: { api: Api; model?: Model; onSaved: (item: Model) => void }) {
  const { write, pending, error } = useWrite(api);
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    const body = { name: values.name, description: values.description || null, ...(model ? { status: values.status } : {}) };
    const result = await write<Model>(model ? `${modelsPath}/${model.id}` : modelsPath, body, model?.version);
    if (result) onSaved(result);
  }
  return <Panel title={model ? "Edit model" : "Create model"}>
    <form onSubmit={submit}><fieldset disabled={pending}>
      <Field label="Model name">{(id) => <input id={id} name="name" required maxLength={200} defaultValue={model?.name} />}</Field>
      <Field label="Description">{(id) => <textarea id={id} name="description" maxLength={2000}
        defaultValue={model?.description ?? ""} />}</Field>
      {model && <Field label="Status" help="Archiving does not remove existing pinned assignments.">
        {(id) => <select id={id} name="status" defaultValue={model.status}>
          <option value="ACTIVE">Active</option><option value="ARCHIVED">Archived</option>
        </select>}</Field>}
      <FormActions submit={model ? "Save model" : "Create model"} />
    </fieldset></form>
    {error && <p role="alert">{error}</p>}
  </Panel>;
}

function ModelVersions({ api, model, canWrite, canReadLedger, canWriteLedger }: {
  api: Api; model: Model; canWrite: boolean; canReadLedger: boolean; canWriteLedger: boolean;
}) {
  const path = `${modelsPath}/${model.id}/versions`;
  const [selected, setSelected] = useState("");
  const [creating, setCreating] = useState(false);
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  function saved(result: VersionDetail) {
    setCreating(false);
    setSelected(result.id);
    setNotice(`Version ${result.version_number} ${result.state === "PUBLISHED" ? "published" : "saved as draft"}.`);
    setRevision((value) => value + 1);
  }
  return <>
    <Panel title="Model versions" description="Weights and tolerances are decimal fractions: 0.60 is 60%.">
      {notice && <p role="status">{notice}</p>}
      <Pages<Page<Version>> key={revision} api={api} url={path}>
        {({ items }) => <Table headings={["Version", "State", "Action"]} rows={items.map((item) => ({
          id: item.id, cells: [item.version_number, item.state, <button type="button" className="secondary"
            aria-pressed={selected === item.id && !creating} onClick={() => { setCreating(false); setSelected(item.id); }}>
            Open v{item.version_number}</button>],
        }))} />}
      </Pages>
      {canWrite && <button type="button" className="secondary" aria-pressed={creating}
        onClick={() => setCreating((value) => !value)}>{creating ? "Cancel new draft" : "New draft"}</button>}
    </Panel>
    {creating && canWrite ? <DraftForm api={api} path={path} canReadLedger={canReadLedger}
      canWriteLedger={canWriteLedger} onSaved={saved} /> : selected &&
      <Read<VersionDetail> api={api} url={`${path}/${selected}`} revision={revision}>
        {(detail) => canWrite && detail.state === "DRAFT"
          ? <DraftForm key={`${detail.id}:${detail.version}`} api={api} path={`${path}/${detail.id}`}
              canReadLedger={canReadLedger} canWriteLedger={canWriteLedger} detail={detail} onSaved={saved} />
          : <Panel title={`Version ${detail.version_number} allocations`}>
            <Table headings={["Asset", "Target", "Tolerance"]} rows={detail.allocations.map((item) => ({
              id: item.security_id ?? "cash",
              cells: [<AllocationLabel api={api} canReadLedger={canReadLedger} asset={item.security_id} />,
                formatDecimal(item.target_weight), formatDecimal(item.tolerance)],
            }))} />
          </Panel>}
      </Read>}
  </>;
}

function AllocationLabel({ api, canReadLedger, asset }: { api: Api; canReadLedger: boolean; asset: string | null }) {
  return asset === null ? <>Cash</> : canReadLedger
    ? <RecordLabel api={api} kind="security" id={asset} /> : <span className="wrap">{asset}</span>;
}

function DraftForm({ api, path, canReadLedger, canWriteLedger, detail, onSaved }: {
  api: Api; path: string; canReadLedger: boolean; canWriteLedger: boolean;
  detail?: VersionDetail; onSaved: (result: VersionDetail) => void;
}) {
  const { write, pending, error } = useWrite(api);
  const [allocations, setAllocations] = useState(() => {
    const initial = detail?.allocations ?? [];
    return initial.some((item) => item.asset_type === "CASH") ? initial : [cashAllocation, ...initial];
  });
  const [choice, setChoice] = useState("");
  const [manualId, setManualId] = useState("");
  const [catalogRevision, setCatalogRevision] = useState(0);
  const [importing, setImporting] = useState(false);
  const [allocationNotice, setAllocationNotice] = useState("");
  const [dirty, setDirty] = useState(() => Boolean(detail && !detail.allocations.some((item) => item.asset_type === "CASH")));
  const [publish, setPublish] = useState(false);
  const chosen = canReadLedger ? choice : manualId.trim();
  function change(rows: Allocation[]) {
    setDirty(true);
    setPublish(false);
    setAllocations(rows);
  }
  function addAllocation(id: string) {
    if (allocations.some((item) => item.security_id === id)) {
      setAllocationNotice("This security is already in the draft.");
      return;
    }
    if (allocations.length >= 1000) {
      setAllocationNotice("This draft already has the maximum of 1,000 allocations.");
      return;
    }
    change([...allocations, { asset_type: "SECURITY", security_id: id, target_weight: "0", tolerance: "0" }]);
    setAllocationNotice("Security added to the draft. Enter its target and tolerance, then save the draft.");
    setManualId("");
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const result = await write<VersionDetail>(path, { allocations }, detail?.version);
    if (result) onSaved(result);
  }
  return <Panel title={detail ? `Edit draft v${detail.version_number}` : "New model version"}
    description="Save the full allocation list before publishing. Publication requires an explicit cash row and weights totaling 1.">
    <form onSubmit={submit}><fieldset disabled={pending || importing}>
      {allocations.map((item, index) => <fieldset key={item.security_id ?? "cash"} className="subpanel">
        <legend><AllocationLabel api={api} canReadLedger={canReadLedger} asset={item.security_id} /></legend>
        <div className="field-grid">
          {(["target_weight", "tolerance"] as const).map((field) => <Field key={field}
            label={field === "target_weight" ? "Target weight" : "Tolerance"}>
            {(id) => <input id={id} required inputMode="decimal" pattern={weightPattern} value={item[field]}
              onChange={(event) => change(allocations.map((row, i) => i === index ? { ...row, [field]: event.target.value } : row))} />}
          </Field>)}
        </div>
        {item.asset_type === "SECURITY" && <button type="button" className="secondary"
          onClick={() => change(allocations.filter((_, i) => i !== index))}>Remove allocation</button>}
      </fieldset>)}
      {canReadLedger ? <SecurityChoice key={catalogRevision} api={api} url="/securities" onChange={setChoice} /> :
        <Field label="Security UUID" help="Use a registered security UUID. Browsing the catalog requires ledger read access.">
          {(id) => <input id={id} value={manualId} maxLength={36} onChange={(event) => setManualId(event.target.value)} />}
        </Field>}
      <div className="actions">
        <button type="button" className="secondary"
          disabled={!chosen || allocations.some((item) => item.security_id === chosen) || allocations.length >= 1000}
          onClick={() => addAllocation(chosen)}>Add security allocation</button>
        <button type="submit">Save draft</button>
        {detail && <button type="button" className="secondary" disabled={dirty} aria-pressed={publish}
          onClick={() => setPublish((value) => !value)}>Publish draft</button>}
      </div>
    </fieldset></form>
    {canReadLedger && <details>
      <summary>Look up a ticker or import from Alpaca</summary>
      <fieldset disabled={pending}>
        <AlpacaImport api={api} canWrite={canWriteLedger} inModel onImporting={setImporting} onSelect={(item) => {
          addAllocation(item.id);
          setChoice("");
          setCatalogRevision((value) => value + 1);
        }} />
      </fieldset>
    </details>}
    {allocationNotice && <p role="status">{allocationNotice}</p>}
    {publish && !dirty && <div className="subpanel">
      <p>Published allocations cannot be edited. Publishing does not assign the model or place trades.</p>
      <button type="button" disabled={pending || importing} onClick={async () => {
        const result = await write<VersionDetail>(`${path}/publish`, {});
        if (result) onSaved(result);
      }}>Confirm publication</button>
    </div>}
    {error && <p role="alert">{error}</p>}
  </Panel>;
}

export function AssignmentsWorkspace({ api, accountPath, canWrite }: { api: Api; accountPath: string; canWrite: boolean }) {
  const [sleeve, setSleeve] = useState<Named>();
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const path = sleeve ? `${accountPath}/sleeves/${sleeve.id}/model-assignments` : "";
  return <>
    <Panel title="Sleeve model assignments" description="A pinned version does not change when a new one is published.">
      <Pages<Page<Named>> api={api} url={`${accountPath}/sleeves`} loadOptions showRefresh={false}>
        {({ items }) => <Field label="Sleeve">{(id) => <select id={id} value={sleeve?.id ?? ""}
          onChange={(event) => { setNotice(""); setSleeve(items.find((item) => item.id === event.target.value)); }}>
          <option value="">Choose a sleeve</option>
          {items.map((item) => <option key={item.id} value={item.id}>{item.name}{active(item) ? "" : " (archived)"}</option>)}
        </select>}</Field>}
      </Pages>
      {notice && <p role="status">{notice}</p>}
      {path && <Pages<Page<Assignment>> key={`${path}:${revision}`} api={api} url={path}>
        {({ items }) => <Table headings={["Model version", "Assigned", "Cash floor amount", "Cash floor weight", "Status"]}
          rows={items.map((item) => ({ id: item.id, cells: [assignmentName(item), dateTime(item.assigned_at),
            formatDecimal(item.minimum_cash_amount), formatDecimal(item.minimum_cash_weight),
            item.superseded_at ? `Superseded ${dateTime(item.superseded_at)}` : "Current",
          ] }))} />}
      </Pages>}
    </Panel>
    {path && sleeve && active(sleeve) && canWrite && <AssignmentForm key={path} api={api} path={path}
      onSaved={() => { setNotice("Model assigned. No trades were placed."); setRevision((value) => value + 1); }} />}
  </>;
}

function AssignmentForm({ api, path, onSaved }: { api: Api; path: string; onSaved: () => void }) {
  const [model, setModel] = useState("");
  const { write, pending, error } = useWrite(api);
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    const result = await write<Assignment>(path, {
      model_version_id: values.model_version_id, minimum_cash_amount: values.minimum_cash_amount,
      minimum_cash_weight: values.minimum_cash_weight,
    });
    if (result) onSaved();
  }
  return <Panel title="Pin a published version">
    <form onSubmit={submit}><fieldset disabled={pending}>
      <Picker<Model> api={api} url={modelsPath} name="model-picker" label="Model"
        help="Choose an active model." options={(items) => items.filter(active).map(named)}
        empty="Choose a model" required onChange={setModel} />
      {model && <Picker<Version> key={model} api={api} url={`${modelsPath}/${model}/versions`} name="model_version_id"
        label="Published version" help="Only published versions can be assigned." empty="Choose a published version" required
        options={(items) => items.filter((item) => item.state === "PUBLISHED")
          .map((item) => ({ id: item.id, label: `Version ${item.version_number}` }))} />}
      <Field label="Minimum cash (USD)">{(id) => <input id={id} name="minimum_cash_amount"
        inputMode="decimal" pattern={moneyPattern} required defaultValue="0" />}</Field>
      <Field label="Minimum cash weight">{(id) => <input id={id} name="minimum_cash_weight"
        inputMode="decimal" pattern={weightPattern} required defaultValue="0" />}</Field>
      <button type="submit" disabled={!model}>Assign model</button>
    </fieldset></form>
    {error && <p role="alert">{error}</p>}
  </Panel>;
}

export function RestrictionsWorkspace({ api, accountPath, canWrite, canReadLedger }: {
  api: Api; accountPath: string; canWrite: boolean; canReadLedger: boolean;
}) {
  const path = `${accountPath}/restrictions`;
  const [selected, setSelected] = useState<Restriction>();
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  return <>
    <Panel title="Buy restrictions" description="Active restrictions apply to purchases in every sleeve of this account.">
      {notice && <p role="status">{notice}</p>}
      <Pages<Page<Restriction>> key={revision} api={api} url={path}>
        {({ items }) => <Table headings={["Type", "Value", "Status", "Reason", ...(canWrite ? ["Action"] : [])]}
          rows={items.map((item) => ({ id: item.id, cells: [item.type,
            item.type === "SECURITY" && canReadLedger ? <RecordLabel api={api} kind="security" id={item.value} accountPath={accountPath} />
              : <span className="wrap">{item.value}</span>, item.status, item.reason,
            ...(canWrite ? [<button type="button" className="secondary" onClick={() => setSelected(item)}>Edit</button>] : []),
          ] }))} />}
      </Pages>
    </Panel>
    {canWrite && <RestrictionForm key={`${selected?.id ?? "new"}:${revision}`} api={api} path={path}
      catalogPath={canReadLedger ? accountPath : ""} restriction={selected}
      onCancel={() => setSelected(undefined)} onSaved={() => {
        setNotice("Restriction saved.");
        setSelected(undefined);
        setRevision((value) => value + 1);
      }} />}
  </>;
}

function RestrictionForm({ api, path, catalogPath, restriction, onCancel, onSaved }: {
  api: Api; path: string; catalogPath: string; restriction: Restriction | undefined;
  onCancel: () => void; onSaved: () => void;
}) {
  const { write, pending, error } = useWrite(api);
  const [type, setType] = useState(restriction?.type ?? "SECURITY");
  const [security, setSecurity] = useState(restriction?.type === "SECURITY" ? restriction.value : "");
  async function submit(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event);
    const result = await write<Restriction>(restriction ? `${path}/${restriction.id}` : path, {
      type, value: type === "SECURITY" && catalogPath ? security : values.value,
      reason: values.reason || null, ...(restriction ? { status: values.status } : {}),
    }, restriction?.version);
    if (result) onSaved();
  }
  return <Panel title={restriction ? "Edit restriction" : "Add restriction"}>
    <form onSubmit={submit}><fieldset disabled={pending}>
      <Field label="Restriction type">{(id) => <select id={id} value={type} onChange={(event) => {
        const next = event.target.value;
        if (next === "SECURITY" || next === "SECTOR" || next === "ESG_TAG") setType(next);
      }}><option value="SECURITY">Security</option><option value="SECTOR">Sector</option>
        <option value="ESG_TAG">ESG tag</option></select>}</Field>
      {type === "SECURITY" && catalogPath ? <>
        {security && <p>Selected: <RecordLabel api={api} kind="security" id={security} accountPath={catalogPath} /></p>}
        <SecurityChoice api={api} url={`${catalogPath}/securities`} onChange={setSecurity} />
      </> : <Field key={type} label={type === "SECURITY" ? "Security UUID" : "Restriction code"}>
        {(id) => <input id={id} name="value" required maxLength={64}
          defaultValue={restriction?.type === type ? restriction.value : ""} />}</Field>}
      <Field label="Reason">{(id) => <textarea id={id} name="reason" maxLength={500}
        defaultValue={restriction?.reason ?? ""} />}</Field>
      {restriction && <Field label="Status">{(id) => <select id={id} name="status" defaultValue={restriction.status}>
        <option value="ACTIVE">Active</option><option value="INACTIVE">Inactive</option>
      </select>}</Field>}
      <div className="actions">
        <button type="submit" disabled={type === "SECURITY" && !!catalogPath && !security}>Save restriction</button>
        {restriction && <button type="button" className="secondary" onClick={onCancel}>Cancel</button>}
      </div>
    </fieldset></form>
    {error && <p role="alert">{error}</p>}
  </Panel>;
}
