// Author: benoitmarsot

import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Api, Page } from "./api";
import { PaneDivider } from "./pane-divider";
import { RecordFields, RecordLabel } from "./record-labels";
import { message, Pages, today } from "./ui";

const MessageComposer = lazy(() => import("./message-composer"));

type Discussion = { id: string; title: string | null; favorite: boolean };
type Message = { id: string; role: "user" | "assistant" | "system"; content: string };
type SavedMessage = { discussion: Discussion; message: Message };
type ModelOption = {
  id: string; model_id: string; model_label: string; effort: Effort; workflows_enabled?: boolean;
};
type LegacyModelOption = { id: string; label: string };
type SleeveProposal = { account_id: string; name: string; confirmation: string };
type Reply = { message: Message; sleeve_proposal: SleeveProposal | null };
type OperationProposal = { label: string; arguments: Record<string, unknown>; confirmation: string };
type PreviewOutcome =
  | { account_id: string; status: "SUCCEEDED"; proposal: { id: string } }
  | { account_id: string; status: "FAILED"; detail: string };

function isRecord(item: unknown): item is Record<string, unknown> {
  return typeof item === "object" && item !== null && !Array.isArray(item);
}

function isPreviewOutcome(item: unknown): item is PreviewOutcome {
  return isRecord(item) && typeof item.account_id === "string" && (
    (item.status === "SUCCEEDED" && isRecord(item.proposal) && typeof item.proposal.id === "string")
    || (item.status === "FAILED" && typeof item.detail === "string")
  );
}

function CommittedOperation({ api, result, onOpenProposal }: {
  api: Api; result: Record<string, unknown>; onOpenProposal: (id: string) => void;
}) {
  const rows: unknown = result.results;
  if (Array.isArray(rows) && rows.every(isPreviewOutcome)) {
    return <div className="subpanel">
      <h3>Rebalance simulation results</h3>
      <p>No cash or orders were posted.</p>
      <ul>{rows.map((row) => <li key={row.account_id}>
        <RecordLabel api={api} kind="account" id={row.account_id} />{": "}
        {row.status === "SUCCEEDED" ? <button type="button" className="secondary"
          onClick={() => onOpenProposal(row.proposal.id)}>Open proposal</button> : row.detail}
      </li>)}</ul>
    </div>;
  }
  return <div className="subpanel">
    <h3>Change committed</h3>
    <RecordFields api={api} record={result} />
    <details><summary>Technical result</summary><pre>{JSON.stringify(result, null, 2)}</pre></details>
  </div>;
}

const discussionsPath = "/ai/discussions";
const discussionTitle = (discussion: Discussion) => discussion.title ?? "Untitled discussion";
const star = "\u2605";
const effortLabels = { low: "Low", medium: "Medium", high: "High" };
type Effort = keyof typeof effortLabels;

function normalizeModelOption(option: ModelOption | LegacyModelOption): ModelOption {
  if ("model_id" in option) return option;
  const efforts: Effort[] = ["low", "medium", "high"];
  const effort = efforts.find((level) => option.id.endsWith(`-${level}`));
  if (!effort) throw new Error("Unrecognized model preset. Restart the API and retry.");
  return {
    id: option.id,
    model_id: option.id.slice(0, -effort.length - 1),
    model_label: option.label.replace(/ \((low|medium|high) effort\)$/i, ""),
    effort,
  };
}

function Markdown({ content, onOpenAccount, draft = false }: {
  content: string; onOpenAccount: (id: string) => void; draft?: boolean;
}) {
  return (
    <div className="chat-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml
        disallowedElements={draft ? ["a", "img"] : ["img"]} unwrapDisallowed={draft} components={{
        table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
        a: ({ href, children }) => {
          const account = href?.match(/^#account=([a-f\d-]{36})$/i)?.[1];
          return account ? <a href={href} onClick={(event) => {
            event.preventDefault();
            onOpenAccount(account);
          }}>{children}</a> : <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
        },
      }}>{content}</ReactMarkdown>
    </div>
  );
}

export function Assistant({ api, accountId, onOpenAccount, onOpenProposal }: {
  api: Api;
  accountId: string | null;
  onOpenAccount: (id: string) => void;
  onOpenProposal: (id: string) => void;
}) {
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [selected, setSelected] = useState<Discussion | null>(null);
  const [splitView, setSplitView] = useState(true);
  const [discussionsWidth, setDiscussionsWidth] = useState(27);
  const [discussionsHeight, setDiscussionsHeight] = useState(25);
  const [activePane, setActivePane] = useState<"discussions" | "chat">("discussions");
  const discussionList = useRef<HTMLDivElement>(null);
  const chatPane = useRef<HTMLElement>(null);
  const [revision, setRevision] = useState(0);
  const [confirmationRevision, setConfirmationRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState("");
  const [draft, setDraft] = useState<{ discussionId: string; markdown: string } | null>(null);
  const [operation, setOperation] = useState<{ discussionId: string; proposal: OperationProposal } | null>(null);
  const [committed, setCommitted] = useState<{ discussionId: string; result: Record<string, unknown> } | null>(null);
  const [catalog, setCatalog] = useState<{ options: ModelOption[] } | { error: string } | null>(null);
  const [catalogRevision, setCatalogRevision] = useState(0);
  const [modelChoice, setModelChoice] = useState("claude-haiku-5-5");
  const [effortChoice, setEffortChoice] = useState("low");

  useEffect(() => {
    const controller = new AbortController();
    api<(ModelOption | LegacyModelOption)[]>(`${discussionsPath}/models`, { signal: controller.signal })
      .then((options) => options.map(normalizeModelOption)).then(
      (options) => { if (!controller.signal.aborted) setCatalog({ options }); },
      (error: unknown) => { if (!controller.signal.aborted) setCatalog({ error: message(error) }); },
    );
    return () => controller.abort();
  }, [api, catalogRevision]);

  const selectedId = selected?.id;
  const showDiscussions = splitView || activePane === "discussions";
  const showChat = splitView || activePane === "chat";
  const paneTitle = activePane === "chat" && selected ? discussionTitle(selected) : "Discussions";
  const paneSizes: CSSProperties & Record<"--discussions-width" | "--discussions-height", string> = {
    "--discussions-width": `${discussionsWidth}%`,
    "--discussions-height": `${discussionsHeight}%`,
  };

  useLayoutEffect(() => {
    if (selectedId) (activePane === "discussions" ? discussionList : chatPane).current?.focus();
  }, [activePane, selectedId]);

  const options = catalog && "options" in catalog ? catalog.options : [];
  const models = new Map(options.map((option) => [option.model_id, option.model_label]));
  const efforts = options.filter((option) => option.model_id === modelChoice);
  const preset = efforts.find((option) => option.effort === effortChoice) ?? efforts[0];

  async function update<T>(action: () => Promise<T>, apply: (result: T) => void) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      apply(await action());
    } catch (error) {
      setError(message(error));
    } finally {
      setBusy(false);
    }
  }

  function openDiscussion(discussion: Discussion) {
    setSelected(discussion);
    setActivePane("chat");
    setError("");
  }

  function createDiscussion() {
    void update(async () => {
      const { items: [existing] } = await api<Page<Discussion>>(`${discussionsPath}?empty_only=true&limit=1`);
      if (existing) return { discussion: existing, created: false };
      const discussion = await api<Discussion>(discussionsPath, { method: "POST" });
      return { discussion, created: true };
    }, ({ discussion, created }) => {
      openDiscussion(discussion);
      if (created) {
        setFavoritesOnly(false);
        setRevision((value) => value + 1);
      }
    });
  }

  function toggleFavorite(discussion: Discussion) {
    void update(() => api<Discussion>(`${discussionsPath}/${discussion.id}/favorite`, {
      method: "PATCH",
      body: JSON.stringify({ favorite: !discussion.favorite }),
    }), (updated) => {
      setSelected((current) => current?.id === updated.id ? updated : current);
      setRevision((value) => value + 1);
    });
  }

  function deleteDiscussion(discussion: Discussion) {
    void update(() => api<Discussion>(`${discussionsPath}/${discussion.id}`, { method: "DELETE" }), () => {
      if (selected?.id === discussion.id) {
        setSelected(null);
        setActivePane("discussions");
      }
      setOperation((current) => current?.discussionId === discussion.id ? null : current);
      setCommitted((current) => current?.discussionId === discussion.id ? null : current);
      setRevision((value) => value + 1);
      discussionList.current?.focus();
    });
  }

  function sendMessage(
    discussion: Discussion, content: string, selectedPreset: ModelOption | undefined,
    onSaved: () => void, onReply: (reply: Reply | null) => void,
  ) {
    const path = `${discussionsPath}/${discussion.id}`;
    setOperation(null);
    setCommitted(null);
    void update(async () => {
      const saved = await api<SavedMessage>(`${path}/messages`, { method: "POST", body: JSON.stringify({ content }) });
      setSelected(saved.discussion);
      if (saved.discussion.title !== discussion.title) setRevision((value) => value + 1);
      onSaved();
      if (!selectedPreset) return null;
      try {
        if (selectedPreset.workflows_enabled) {
          const stream = await api.stream("/ai/chat", {
            method: "POST",
            body: JSON.stringify({
              discussion_id: discussion.id, message_id: saved.message.id, model: selectedPreset.id, account_id: accountId,
              local_date: today(),
            }),
          });
          return await readWorkflow(
            stream, setProgress,
            (markdown) => setDraft({ discussionId: discussion.id, markdown }),
            (proposal) => setOperation({ discussionId: discussion.id, proposal }),
          );
        }
        return await api<Reply>(`${path}/reply`, {
          method: "POST", body: JSON.stringify({ message_id: saved.message.id, model: selectedPreset.id }),
        });
      } catch (error) {
        throw new Error(`Message saved, but the reply could not be generated. ${message(error)}`);
      } finally {
        setProgress("");
        setDraft(null);
      }
    }, onReply);
  }

  function confirmSleeve(discussion: Discussion, confirmation: string, onConfirmed: () => void) {
    void update(() => api<unknown>(`${discussionsPath}/${discussion.id}/confirm-sleeve`, {
      method: "POST", body: JSON.stringify({ confirmation }),
    }), () => {
      onConfirmed();
      setConfirmationRevision((value) => value + 1);
    });
  }

  function confirmOperation(discussionId: string, confirmation: string) {
    void update(() => api<Record<string, unknown>>(`${discussionsPath}/${discussionId}/confirm-operation`, {
      method: "POST", body: JSON.stringify({ confirmation }),
    }), (result) => {
      setOperation(null);
      setCommitted({ discussionId, result });
      setConfirmationRevision((value) => value + 1);
    });
  }

  return (
    <aside className="assistant-panel" id="assistant-panel" aria-label="Assistant" tabIndex={-1} style={paneSizes}>
      <header className="assistant-titlebar">
        <button type="button" aria-label="Go to discussions" title="Go to discussions"
          disabled={activePane === "discussions"} onClick={() => setActivePane("discussions")}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="M7 4 3 8l4 4M3 8h10" />
          </svg>
        </button>
        <button type="button" aria-label="Go to chat" title="Go to chat"
          disabled={!selected || activePane === "chat"} onClick={() => setActivePane("chat")}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="m9 4 4 4-4 4M3 8h10" />
          </svg>
        </button>
        <div className="assistant-heading">
          <span className="eyebrow">Assistant</span>
          <strong title={paneTitle}>{paneTitle}</strong>
        </div>
        <button type="button" aria-label="New discussion" title="New discussion" disabled={busy} onClick={createDiscussion}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="M3 8h10M8 3v10" />
          </svg>
        </button>
        <button type="button" aria-label="Show discussions alongside chat" aria-pressed={splitView}
          aria-controls="assistant-discussions assistant-chat"
          title={splitView ? "Use one pane at a time" : "Show discussions alongside chat"}
          onClick={() => setSplitView((split) => !split)}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true">
            <rect x="2.5" y="2.5" width="11" height="11" rx="1.5" />
            <path d="M7 2.5v11" />
          </svg>
        </button>
      </header>
      <section className="discussion-pane" id="assistant-discussions" aria-label="Discussions"
        hidden={!showDiscussions}>
        <div className="tab-strip" role="group" aria-label="Discussion lists">
          <button type="button" aria-pressed={!favoritesOnly} onClick={() => setFavoritesOnly(false)}>Discussions</button>
          <button type="button" aria-label="Starred discussions" title="Starred discussions"
            aria-pressed={favoritesOnly} onClick={() => setFavoritesOnly(true)}>{star}</button>
        </div>
        <div className="discussion-list" ref={discussionList} role="region"
          aria-label={favoritesOnly ? "Starred discussions" : "Discussion history"} tabIndex={0}>
          {!showChat && error && <p role="alert">{error}</p>}
          <Pages<Page<Discussion>>
            key={revision}
            api={api}
            showRefresh={false}
            url={`${discussionsPath}?favorites_only=${favoritesOnly}`}
          >
            {({ items }) => items.length ? (
              <ul>
                {items.map((discussion) => (
                  <li key={discussion.id} className="discussion-row">
                    <button type="button" className="secondary discussion-select" title={discussionTitle(discussion)}
                      aria-label={discussion.favorite ? `Starred: ${discussionTitle(discussion)}` : undefined}
                      aria-current={selected?.id === discussion.id ? "true" : undefined}
                      disabled={busy} onClick={() => openDiscussion(discussion)}>
                      {discussion.favorite && <span aria-hidden="true">{star}{" "}</span>}
                      {discussionTitle(discussion)}
                    </button>
                    <button type="button" className="secondary discussion-delete" title="Delete discussion and its messages"
                      aria-label={`Delete ${discussionTitle(discussion)}`}
                      disabled={busy} onClick={() => deleteDiscussion(discussion)}>
                      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
                        strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M2.5 4.5h11m-9.75 0 .75 9h7l.75-9M6 4.5v-2h4v2M6.5 7v4m3-4v4" />
                      </svg>
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p className="muted">{favoritesOnly ? "No starred discussions yet." : "No discussions yet."}</p>}
          </Pages>
        </div>
      </section>
      {splitView && <>
        <PaneDivider className="discussion-resize" label="Discussions width" controls="assistant-discussions"
          min={24} max={55} value={discussionsWidth} onResize={setDiscussionsWidth} />
        <PaneDivider className="discussion-resize" label="Discussions height" controls="assistant-discussions"
          orientation="horizontal" min={20} max={50} value={discussionsHeight} onResize={setDiscussionsHeight} />
      </>}
      <section className="discussion-chat" id="assistant-chat" ref={chatPane} tabIndex={-1}
        aria-label={selected ? `Chat: ${discussionTitle(selected)}` : "Chat"} hidden={!showChat}>
        {selected ? <Transcript
            key={selected.id} api={api} discussion={selected} busy={busy}
            confirmationRevision={confirmationRevision}
            modelsLoading={catalog === null} hasModel={Boolean(preset)}
            draft={draft?.discussionId === selected.id ? draft.markdown : ""}
            onOpenAccount={onOpenAccount}
            onSend={(content, onSaved, onReply) => sendMessage(selected, content, preset, onSaved, onReply)}
            onConfirm={(confirmation, onConfirmed) => confirmSleeve(selected, confirmation, onConfirmed)}
            updates={<>
              {operation?.discussionId === selected.id && (
                <div className="subpanel">
                  <h3>Confirm: {operation.proposal.label}</h3>
                  <RecordFields api={api} record={operation.proposal.arguments} />
                  <details><summary>Exact operation inputs</summary>
                    <pre>{JSON.stringify(operation.proposal.arguments, null, 2)}</pre>
                  </details>
                  <div className="actions">
                    <button type="button" disabled={busy}
                      onClick={() => confirmOperation(selected.id, operation.proposal.confirmation)}>Confirm change</button>
                    <button type="button" className="secondary" disabled={busy}
                      onClick={() => setOperation(null)}>Dismiss</button>
                  </div>
                </div>
              )}
              {committed?.discussionId === selected.id && (
                <CommittedOperation api={api} result={committed.result} onOpenProposal={onOpenProposal} />
              )}
            </>}
            composerNotices={<>
              {error && <p role="alert">{error}</p>}
              {progress && <p role="status">{progress}</p>}
              {!catalog && <p role="status">Loading models...</p>}
              {catalog && "error" in catalog && <>
                <p role="alert">Could not load models. {catalog.error}</p>
                <button type="button" className="secondary" disabled={busy}
                  onClick={() => { setCatalog(null); setCatalogRevision((value) => value + 1); }}>Retry models</button>
              </>}
              {catalog && "options" in catalog && !models.size && <p className="muted">No model providers are configured.</p>}
              {preset && <p className="muted" id="assistant-provider-notice">Your recent messages go to the selected provider. Use synthetic data only.</p>}
            </>}
            composerControls={<>
              <button type="button" className="secondary" disabled={busy} aria-label="Star discussion"
                aria-pressed={selected.favorite} title={selected.favorite ? "Unstar discussion" : "Star discussion"}
                onClick={() => toggleFavorite(selected)}>
                {selected.favorite ? star : "\u2606"}
              </button>
              <div className="assistant-settings" role="group" aria-label="Assistant settings">
                <select aria-label="Model" aria-describedby={preset ? "assistant-provider-notice" : undefined}
                  title="Model" value={preset?.model_id ?? ""} disabled={busy || !models.size}
                  onChange={(event) => setModelChoice(event.target.value)}>
                  <option value="">Save only (no model)</option>
                  {[...models].map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                </select>
                <select aria-label="Effort" title="Effort" value={preset?.effort ?? ""} disabled={busy || !preset}
                  onChange={(event) => setEffortChoice(event.target.value)}>
                  {!preset && <option value="">N/A</option>}
                  {efforts.map((option) => (
                    <option key={option.id} value={option.effort}>{effortLabels[option.effort]}</option>
                  ))}
                </select>
              </div>
            </>}
          /> : <div className="chat-empty">
            <svg className="assistant-mark" width="44" height="44" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M10 3c0 5-2 7-7 7 5 0 7 2 7 7 0-5 2-7 7-7-5 0-7-2-7-7Zm8 11v6m-3-3h6m-2-14v4m-2-2h4" />
            </svg>
            <h2>Portfolio assistant</h2>
            {error && <p role="alert">{error}</p>}
            <p className="muted">Select a discussion or start a new one.</p>
          </div>}
      </section>
    </aside>
  );
}

async function readWorkflow(
  stream: ReadableStream<Uint8Array>, progress: (label: string) => void,
  showDraft: (markdown: string) => void, propose: (proposal: OperationProposal) => void,
): Promise<Reply> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let pending: OperationProposal | undefined;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) throw new Error("The workflow ended without an answer.");
      buffer += decoder.decode(new Uint8Array(value), { stream: true });
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        const [event, data] = buffer.slice(0, end).split("\n", 2);
        buffer = buffer.slice(end + 2);
        if (!event?.startsWith("event: ") || !data?.startsWith("data: ")) continue;
        const payload = JSON.parse(data.slice(6));
        switch (event.slice(7)) {
          case "tool_started": progress(`${payload.label}…`); break;
          case "tool_finished": progress(`${payload.label}: ${payload.outcome.replaceAll("_", " ")}`); break;
          case "draft":
            if (typeof payload.markdown === "string") showDraft(payload.markdown);
            break;
          case "confirmation_required": pending = payload; break;
          case "answer":
            if (pending) propose(pending);
            return { message: payload, sleeve_proposal: null };
          case "error":
            throw new Error(`${payload.detail ?? payload.code}${payload.request_id ? ` Request ID: ${payload.request_id}` : ""}`);
        }
      }
    }
  } finally {
    await reader.cancel();
  }
}

function Transcript({ api, discussion, confirmationRevision, busy, modelsLoading, hasModel, draft, onOpenAccount, onSend, onConfirm,
  updates, composerNotices, composerControls }: {
  api: Api;
  discussion: Discussion;
  confirmationRevision: number;
  busy: boolean;
  modelsLoading: boolean;
  hasModel: boolean;
  draft: string;
  onOpenAccount: (id: string) => void;
  onSend: (content: string, onSaved: () => void, onReply: (reply: Reply | null) => void) => void;
  onConfirm: (confirmation: string, onConfirmed: () => void) => void;
  updates: ReactNode;
  composerNotices: ReactNode;
  composerControls: ReactNode;
}) {
  const [pageKey, setPageKey] = useState(0);
  const [latestReply, setLatestReply] = useState<Message | null>(null);
  const [proposal, setProposal] = useState<SleeveProposal | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const followLatest = useRef(true);
  const revealed = useRef(false);

  const revealDiscussion = useCallback((messages: HTMLElement | null) => {
    const scroll = viewport.current;
    if (!messages || !scroll || revealed.current) return;
    revealed.current = true;
    scroll.scrollTop = scroll.scrollHeight;
  }, []);

  useLayoutEffect(() => {
    const scroll = viewport.current;
    const content = transcript.current;
    if (!scroll || !content) return;
    const align = () => { if (followLatest.current) scroll.scrollTop = scroll.scrollHeight; };
    const observer = new ResizeObserver(align);
    observer.observe(scroll);
    observer.observe(content);
    align();
    return () => observer.disconnect();
  }, []);

  function send(content: string, clear: () => void) {
    setProposal(null);
    onSend(content, () => {
      clear();
      followLatest.current = true;
      setLatestReply(null);
      setPageKey((value) => value + 1);
    }, (reply) => {
      if (!reply) return;
      setProposal(reply.sleeve_proposal);
      setLatestReply(reply.message);
    });
  }

  return (
    <>
      <div className="discussion-transcript" role="region" aria-label="Discussion messages" tabIndex={0}
        ref={viewport} onScroll={({ currentTarget: scroll }) => {
          followLatest.current = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop <= 24;
        }}>
        <div className="discussion-transcript-content" ref={transcript}>
          <Pages<Page<Message>> key={`${pageKey}:${confirmationRevision}`} api={api} showRefresh={false} prependIn={viewport}
            url={`${discussionsPath}/${discussion.id}/messages`}>
            {({ items }) => {
              const chronological = [...items].reverse();
              if (latestReply && !items.some((entry) => entry.id === latestReply.id)) chronological.push(latestReply);
              return chronological.length ? <ol ref={revealDiscussion}>
                {chronological.map((entry) => (
                  <li key={entry.id} data-message-role={entry.role}>
                    <strong>{entry.role === "user" ? "You" : entry.role === "assistant" ? "Assistant" : "System"}</strong>
                    {entry.role === "system"
                      ? <div className="chat-system-message">{entry.content}</div>
                      : <Markdown content={entry.content} onOpenAccount={onOpenAccount} />}
                  </li>
                ))}
              </ol> : <p className="muted" ref={revealDiscussion}>No messages yet.</p>;
            }}
          </Pages>
          {draft && <div className="subpanel">
            <strong>Assistant draft (unverified)</strong>
            <Markdown content={draft} onOpenAccount={onOpenAccount} draft />
          </div>}
          {proposal && (
            <div className="subpanel wrap">
              <h3>Confirm sleeve creation</h3>
              <p>Create <strong>{proposal.name}</strong> in account <strong>
                <RecordLabel api={api} kind="account" id={proposal.account_id} /></strong>?</p>
              <div className="actions">
                <button type="button" disabled={busy}
                  onClick={() => onConfirm(proposal.confirmation, () => setProposal(null))}>Create sleeve</button>
                <button type="button" className="secondary" disabled={busy} onClick={() => setProposal(null)}>Dismiss</button>
              </div>
            </div>
          )}
          {updates}
        </div>
      </div>
      <div className="discussion-composer">
        <div className="composer-notices">{composerNotices}</div>
        <Suspense fallback={<p role="status">Loading editor...</p>}>
          <MessageComposer busy={busy} modelsLoading={modelsLoading} hasModel={hasModel} controls={composerControls} onSend={send} />
        </Suspense>
      </div>
    </>
  );
}
