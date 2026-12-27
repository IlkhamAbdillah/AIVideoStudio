"use client";

import { ArrowUp, Check, ListChecks, Plus, Square, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Confirm, CopyButton, Loading, Notice, Problem } from "@/components/common";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, type Chat, type ChatHead, type ChatMessage, type Project, type Rule } from "@/lib/api";
import { drafts } from "@/lib/draft";
import { when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const STARTERS = ["Give me five ideas for the opening of this video.", "What is weak in the current script?", "Suggest a title and three variants."];

/** Talking about a project. Nothing here starts work: only the instruction form does. */
export function ProjectChat({ project }: { project: Project }) {
  const { data, error, mutate } = useApi<{ chats: ChatHead[] }>(`/chats?project_id=${project.id}`);
  const [chosen, setChosen] = useState<number | "new" | null>(null);
  if (error) return <Problem error={error} retry={() => mutate()} />;
  if (!data) return <Loading />;
  const current = chosen === "new" ? null : data.chats.find((c) => c.id === chosen) ?? data.chats[0] ?? null;
  return (
    <div className="mx-auto max-w-3xl">
      {data.chats.length > 0 && (
        <div className="mb-5 flex items-center gap-2">
          <NativeSelect aria-label="Conversation" className="min-w-0 flex-1" value={current?.id ?? "new"} onChange={(e) => setChosen(e.target.value === "new" ? "new" : Number(e.target.value))}>
            {!current && <NativeSelectOption value="new">New chat</NativeSelectOption>}
            {data.chats.map((c) => <NativeSelectOption key={c.id} value={c.id}>{c.title}, {when(c.updated_at)}</NativeSelectOption>)}
          </NativeSelect>
          {current && <Remove chat={current} onDone={() => setChosen(null)} />}
          <Button variant="outline" disabled={!current} onClick={() => setChosen("new")}><Plus /> New chat</Button>
        </div>
      )}
      <Conversation key={current?.id ?? "new"} project={project} id={current?.id ?? null} onStarted={setChosen} />
    </div>
  );
}

function Remove({ chat, onDone }: { chat: ChatHead; onDone: () => void }) {
  const [asking, setAsking] = useState(false);
  const { busy, run } = useAction();
  return (
    <>
      <Button size="icon" variant="ghost" aria-label="Delete chat" title="Delete chat" disabled={chat.answering || !!busy} onClick={() => setAsking(true)}><Trash2 /></Button>
      <Confirm open={asking} onClose={() => setAsking(false)} title="Delete this chat?" action="Delete" destructive onConfirm={() => void run("delete", async () => { await api(`/chats/${chat.id}`, { method: "DELETE" }); onDone(); await refresh("/chats?"); }, "Chat deleted")}>
        “{chat.title}” cannot be restored. The project and its videos are not affected.
      </Confirm>
    </>
  );
}

function Conversation({ project, id, onStarted }: { project: Project; id: number | null; onStarted: (id: number) => void }) {
  const { data, error, mutate } = useApi<Chat>(id ? `/chats/${id}` : null);
  const [text, setText] = useState("");
  const { busy, run } = useAction();
  const end = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const closed = project.stored || project.archived;
  const last = data?.messages.at(-1);
  const answering = !!data?.answering;

  useEffect(() => {
    // Stay at the newest text, unless the reader has scrolled up.
    const watch = () => { follow.current = window.innerHeight + window.scrollY > document.documentElement.scrollHeight - 120; };
    window.addEventListener("scroll", watch, { passive: true });
    return () => window.removeEventListener("scroll", watch);
  }, []);
  useEffect(() => {
    if (follow.current && last) end.current?.scrollIntoView({ block: "end" });
  }, [last]);

  const send = (message: string) => run("send", async () => {
    const chat = await api<Chat>(id ? `/chats/${id}/messages` : "/chats", { body: id ? { message } : { project_id: project.id, message } });
    setText("");
    follow.current = true;
    if (id) await mutate(chat, { revalidate: false });
    await refresh("/chats?");
    if (!id) onStarted(chat.id);
  });

  if (error) return <Problem error={error} retry={() => mutate()} />;
  return (
    <div>
      {id && !data && <Loading />}
      {!id && (
        <div className="pt-6 pb-8">
          <h2 className="text-lg font-semibold">Talk about “{project.name}”</h2>
          <p className="mt-1 max-w-[62ch] text-muted-foreground">Claude knows the rules, scripts, files and earlier tasks of this project. It only reads and answers here. To make or change a video, send an instruction.</p>
          {!closed && <div className="mt-5 flex flex-wrap gap-2">{STARTERS.map((s) => <Button key={s} size="sm" variant="outline" className="h-auto py-1.5 text-left whitespace-normal" onClick={() => setText(s)}>{s}</Button>)}</div>}
        </div>
      )}
      <div className="space-y-6" aria-live="polite" aria-busy={answering}>{data?.messages.map((m) => <Message key={m.id} message={m} project={project} />)}</div>
      {closed ? (
        <p className="mt-6 text-muted-foreground">{project.stored ? "This project is stored on another drive. Move it back under Storage to continue." : "This project is archived. Restore it with Edit to continue."}</p>
      ) : (
        <form className="sticky bottom-0 mt-6 bg-background pt-2 pb-4" onSubmit={(e) => { e.preventDefault(); if (text.trim() && !answering && !busy) void send(text); }}>
          <div className="relative">
            <Textarea
              aria-label="Message" placeholder="Ask, or think out loud" rows={2} maxLength={20000} value={text} onChange={(e) => setText(e.target.value)} className="max-h-60 min-h-18 bg-card pr-13"
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }}
            />
            {answering ? (
              <Button type="button" size="icon" variant="outline" className="absolute right-2.5 bottom-2.5" aria-label="Stop answering" title="Stop answering" disabled={!!busy} onClick={() => run("stop", () => api(`/chats/${id}/stop`, { method: "POST" }))}><Square /></Button>
            ) : (
              <Button type="submit" size="icon" className="absolute right-2.5 bottom-2.5" aria-label="Send" title="Send" disabled={!text.trim() || !!busy}><ArrowUp /></Button>
            )}
          </div>
        </form>
      )}
      <div ref={end} />
    </div>
  );
}

function Message({ message: m, project }: { message: ChatMessage; project: Project }) {
  if (m.role === "user") return <div className="ml-auto w-fit max-w-[85%] rounded-lg bg-muted px-4 py-2.5 break-words whitespace-pre-wrap"><span className="sr-only">You: </span>{m.text}</div>;
  return (
    <div className="min-w-0 space-y-3">
      <span className="sr-only">Claude: </span>
      {m.text && <Rich text={m.text} project={project} finished={m.status !== "running"} written={m.created_at} />}
      {m.status === "running" && <p className="flex items-center gap-2 text-xs text-live"><span className="live-dot size-1.5 rounded-full bg-live" aria-hidden /> {m.activity ?? "Thinking"}</p>}
      {m.status === "cancelled" && <p className="text-xs text-muted-foreground">Stopped.</p>}
      {m.status === "failed" && <Notice tone="destructive" title={m.error}>{m.error_hint}</Notice>}
    </div>
  );
}

type Around = { project: Project; finished: boolean; written: string };
const Answer = createContext<Around | null>(null);

// Always the same object: with a new one, React would build the blocks again and close a dialog that is open in them.
const COMPONENTS: Components = {
  a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer" className="underline underline-offset-3">{children}</a>,
  img: ({ alt }) => <span>{alt}</span>, // nothing is loaded from other places
  table: ({ children }) => <div className="overflow-x-auto"><table>{children}</table></div>,
  pre: ({ children, node }) => {
    const code = node?.children[0];
    const content = code?.type === "element" ? code.children.map((c) => (c.type === "text" ? c.value : "")).join("").trimEnd() : "";
    const names = code?.type === "element" ? code.properties.className : undefined;
    return <Block language={Array.isArray(names) ? String(names[0]).replace(/^language-/, "") : ""} text={content}>{children}</Block>;
  },
};

function Block({ language, text, children }: { language: string; text: string; children: React.ReactNode }) {
  const around = useContext(Answer)!;
  if (language === "instruction") return <Instruction text={text} project={around.project} finished={around.finished} />;
  const rule = /^rule(-replace)?:(.+)$/.exec(language);
  if (rule) return <RuleText text={text} name={rule[2]} replace={!!rule[1]} {...around} />;
  return <pre>{children}</pre>;
}

function Rich({ text, ...around }: Around & { text: string }) {
  return <div className="prose-chat"><Answer value={around}><Markdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>{text}</Markdown></Answer></div>;
}

function Instruction({ text, project, finished }: { text: string; project: Project; finished: boolean }) {
  const router = useRouter();
  return (
    <div className="my-4 rounded-lg border bg-card">
      <p className="px-4 py-3 whitespace-pre-wrap">{text}</p>
      {finished && (
        <div className="flex flex-wrap items-center gap-2 border-t px-4 py-2.5">
          <Button size="sm" onClick={() => { drafts.set(project.id, text); router.push(`/project?id=${project.id}&tab=instructions`); }}><ListChecks /> Use as instruction</Button>
          <CopyButton text={text} label="Copy" />
          <span className="text-xs text-muted-foreground">You can edit it before you send it.</span>
        </div>
      )}
    </div>
  );
}

/** A rule that Claude suggests. The button saves it in the project; whether it is in use is read from the rule file itself. */
function RuleText({ text, name, replace, project, finished, written }: { text: string; name: string; replace: boolean } & Around) {
  const { data } = useApi<{ project: Rule[] }>(`/projects/${project.id}/rules`);
  const [asking, setAsking] = useState(false);
  const { busy, run } = useAction();
  const rule = data?.project.find((r) => r.name === name);
  const wanted = text.trim();
  const inUse = !!rule && !!wanted && (replace ? rule.content.trim() === wanted : rule.content.includes(wanted));
  const save = () => run("apply", async () => {
    const note = "From the chat";
    if (replace) await api(`/projects/${project.id}/rules`, { method: "PUT", body: { name, content: `${wanted}\n`, base_version: rule!.version, note } });
    else await api(`/projects/${project.id}/rules/add`, { body: { name, text: wanted, note } });
    await refresh("/projects", "/rules");
  }, `Saved in ${rule?.title}`);
  return (
    <div role="group" aria-label={`Rule for ${rule?.title ?? name}`} className="my-4 rounded-lg border bg-card">
      <p className="border-b px-4 py-2 text-xs text-muted-foreground">{rule?.title ?? name}{replace ? ", whole new text" : ", added at the end"}</p>
      <p className="px-4 py-3 whitespace-pre-wrap">{text}</p>
      {finished && (
        <div className="flex flex-wrap items-center gap-2 border-t px-4 py-2.5">
          {inUse ? <span className="flex items-center gap-1.5 text-success"><Check className="size-4" aria-hidden /> In the project rules</span>
            : rule && <Button size="sm" disabled={!!busy || project.stored || !wanted} onClick={() => (replace ? setAsking(true) : void save())}><ListChecks /> {replace ? "Replace" : "Add to"} {rule.title}</Button>}
          <CopyButton text={text} label="Copy" />
          {rule ? <Link href={`/project?id=${project.id}&tab=rules`} className="text-xs text-muted-foreground underline underline-offset-3 hover:text-foreground">Open rules</Link>
            : data && <span className="text-xs text-muted-foreground">This is not a rule file of the project. Copy the text to the place where it belongs.</span>}
        </div>
      )}
      {rule && (
        <Confirm open={asking} onClose={() => setAsking(false)} title={`Replace ${rule.title}?`} action="Replace" onConfirm={() => void save()}>
          {new Date(rule.updated_at) > new Date(written) && "The file has changed since Claude wrote this text, and those changes would be lost from it. "}The text above becomes the whole file. The current text stays available as version {rule.version} under Rules.
        </Confirm>
      )}
    </div>
  );
}
