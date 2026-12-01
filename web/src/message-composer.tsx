// Author: benoitmarsot

import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Editor, editorViewCtx, editorViewOptionsCtx, rootCtx } from "@milkdown/kit/core";
import { history } from "@milkdown/kit/plugin/history";
import { listener, listenerCtx } from "@milkdown/kit/plugin/listener";
import {
  commonmark, imageAttr, imageSchema, insertImageCommand, insertImageInputRule, updateImageCommand,
} from "@milkdown/kit/preset/commonmark";
import { getMarkdown, replaceAll } from "@milkdown/kit/utils";
import { Milkdown, MilkdownProvider, useEditor } from "@milkdown/react";
import "@milkdown/kit/prose/view/style/prosemirror.css";

type Props = {
  busy: boolean;
  modelsLoading: boolean;
  hasModel: boolean;
  controls: ReactNode;
  onSend: (content: string, onSaved: () => void) => void;
};

const imagePlugins = [imageAttr, ...imageSchema, insertImageCommand, insertImageInputRule, updateImageCommand];
const chatPreset = commonmark.filter((plugin) => !imagePlugins.some((imagePlugin) => imagePlugin === plugin));
const maxMessageLength = 4000;

export default function MessageComposer(props: Props) {
  return <MilkdownProvider><Composer {...props} /></MilkdownProvider>;
}

function Composer({ busy, modelsLoading, hasModel, controls, onSend }: Props) {
  const [length, setLength] = useState(0);
  const { get, loading } = useEditor((root) => Editor.make()
    .config((ctx) => {
      ctx.set(rootCtx, root);
      ctx.set(editorViewOptionsCtx, {
        attributes: { role: "textbox", "aria-label": "Message", "aria-multiline": "true" },
      });
      ctx.get(listenerCtx).updated((ctx) => {
        setLength(Array.from(getMarkdown()(ctx).trimEnd()).length);
      });
    })
    .use(chatPreset)
    .use(history)
    .use(listener));
  const editor = loading ? undefined : get();

  useEffect(() => {
    editor?.action((ctx) => ctx.get(editorViewCtx).setProps({
      editable: () => !busy,
    }));
  }, [busy, editor]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editor || busy || modelsLoading) return;
    const markdown = editor.action(getMarkdown()).trimEnd();
    if (!markdown || Array.from(markdown).length > maxMessageLength) return;
    onSend(markdown, () => {
      editor.action(replaceAll("", true));
      setLength(0);
    });
  }

  return (
    <form className="message-composer" onSubmit={submit}>
      <div className="chat-markdown message-editor"><Milkdown /></div>
      {length > maxMessageLength && <p role="alert">Messages must be 4,000 characters or fewer.</p>}
      <div className="composer-toolbar">
        {controls}
        <button type="submit" disabled={!editor || busy || modelsLoading || !length || length > maxMessageLength}>
          {hasModel ? "Send" : "Save message"}
        </button>
      </div>
    </form>
  );
}
