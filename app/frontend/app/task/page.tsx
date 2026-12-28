"use client";

import { Check, CheckCircle2, ChevronRight, CircleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { AssetDialog } from "@/components/assets";
import { Confirm, Empty, Facts, Field, Fold, Loading, Notice, PageHeader, Panel, Problem, Section } from "@/components/common";
import { ComputerLoad } from "@/components/load";
import { PlanSteps } from "@/components/plan";
import { Status } from "@/components/status";
import { Elapsed } from "@/components/tasks";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { Player, videoName } from "@/components/video";
import { api, query, type Answer, type LogEntry, type TaskDetail } from "@/lib/api";
import { bytes, clock, exact, FORMAT_NAME, seconds, taskKind, time } from "@/lib/format";
import { refresh, useAction, useApi, useLive, type LiveEvent } from "@/lib/hooks";

function TaskPage() {
  const id = Number(useSearchParams().get("id"));
  const { data: t, error, mutate } = useApi<TaskDetail>(id ? `/tasks/${id}` : null);
  if (!id) return <Empty>No task was chosen.</Empty>;
  if (error) return <Problem error={error} retry={() => mutate()} />;
  if (!t || !(t.id === id || t.task_ids?.includes(id))) return <Loading rows={5} />;
  return <View key={id} t={t} />;
}

function View({ t }: { t: TaskDetail }) {
  const { busy, run } = useAction();
  const [cancelling, setCancelling] = useState(false);
  const act = (name: string, path: string, body?: object, message?: string) => run(name, async () => { await api(`/tasks/${t.id}/${path}`, { method: "POST", body }); await refresh("/tasks", "/projects"); }, message);
  const retryable = t.status === "failed" || t.status === "cancelled";
  return (
    <div className="space-y-8">
      <div>
        <PageHeader title={`Task ${t.id}: ${taskKind(t)}`} note={<><Link href={`/project?id=${t.project_id}`} className="underline underline-offset-3 hover:text-foreground">{t.project_name}</Link>, {FORMAT_NAME[t.target_format].toLowerCase()}{t.scope === "format" && " only"}{t.scene_ref && `, ${t.scene_ref}`}</>}>
          {t.active && <Button variant="outline" disabled={!!busy} onClick={() => setCancelling(true)}>Cancel task</Button>}
          {retryable && t.can_resume && <Button disabled={!!busy} onClick={() => act("resume", "retry", { mode: "resume" }, "Added to the queue")}>Continue</Button>}
          {retryable && <Button variant={t.can_resume ? "outline" : "default"} disabled={!!busy} onClick={() => act("fresh", "retry", { mode: "fresh" }, "Added to the queue")}>{t.can_resume ? "Start over" : "Retry"}</Button>}
        </PageHeader>
        <Panel className="p-4">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1" role="status">
            <Status status={t.status} className="text-sm" />
            {t.active && t.status_detail && <span className="min-w-0 break-words">{t.status_detail}</span>}
            <span className="ml-auto text-muted-foreground"><Elapsed task={t} /></span>
          </div>
          <div className="mt-3 border-t pt-3"><p className="max-h-72 max-w-[80ch] overflow-y-auto break-words whitespace-pre-wrap">{t.instruction}</p></div>
        </Panel>
      </div>
      {t.error_message && !t.active && <Notice tone="destructive" title={t.error_message}>{t.error_hint}</Notice>}
      {!!t.answers?.length && <Answers answers={t.answers} />}
      {t.status === "needs_input" && <Decision t={t} />}
      {t.planning && t.result && <PlanSummary t={t} />}
      {t.plan && <PlanSteps plan={t.plan} />}
      {t.status === "planned" && <Section title="Change the plan"><Reply t={t} label="Send to Claude" hint="Say what should be different. Claude then writes a new plan that takes the place of this one." /></Section>}
      {!t.planning && t.result && <Result t={t} />}
      {t.videos.length > 0 && (
        <Section title="Videos from this task">
          <ul className="grid items-end gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {t.videos.map((v) => <li key={v.id}><Player video={v} className={v.format === "short" ? "max-w-56" : undefined} /><p className="mt-1.5 text-xs text-muted-foreground">{FORMAT_NAME[v.format]}, {videoName(v).toLowerCase()}</p></li>)}
          </ul>
        </Section>
      )}
      {t.active && t.status !== "queued" && <ComputerLoad />}
      <Files t={t} />
      <Log t={t} />
      <Attempts t={t} />
      {!t.active && t.status !== "needs_input" && t.status !== "planned" && !t.plan?.replaced_by && !retryable && <Section title="Follow up"><Reply t={t} label="Send to Claude" hint="Continues the same conversation as a new task." /></Section>}
      {(t.parent_task_id || t.follow_ups.length > 0) && (
        <p className="text-muted-foreground">
          {t.parent_task_id && <>Continues <Link className="underline" href={`/task?id=${t.parent_task_id}`}>task {t.parent_task_id}</Link>. </>}
          {t.follow_ups.map((n) => <span key={n}>Continued in <Link className="underline" href={`/task?id=${n}`}>task {n}</Link>. </span>)}
        </p>
      )}
      <Confirm open={cancelling} onClose={() => setCancelling(false)} title={`Cancel task ${t.id}?`} action="Cancel task" destructive onConfirm={() => void act("cancel", "cancel")}>
        Claude stops at once. Files that already exist are kept, and you can continue the task later.
      </Confirm>
    </div>
  );
}

function Reply({ t, label, hint, approved = [] }: { t: TaskDetail; label: string; hint: string; approved?: number[] }) {
  const [text, setText] = useState("");
  const [shared, setShared] = useState(false);
  const key = useRef<string | null>(null);
  const { busy, run } = useAction();
  const router = useRouter();
  const send = async (path: string, body: object, message: string) => {
    key.current ??= crypto.randomUUID(); // a second click or a lost response cannot send it twice
    const next = await run(path, () => api<TaskDetail>(`/tasks/${t.id}/${path}`, { body: { ...body, message: text, request_key: key.current } }), message);
    key.current = null;
    if (!next) return;
    await refresh("/tasks", "/projects", "/rules");
    if (next.id !== t.id) router.push(`/task?id=${next.id}`);
  };
  return (
    <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); void send("reply", { shared_files: shared }, t.status === "needs_input" ? "Answer sent" : "Added to the queue"); }}>
      <Field label={approved.length ? "Your answer (optional if you approve)" : "Your answer"} hint={hint}><Textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} /></Field>
      {t.scope === "format" && t.type !== "production" && !approved.length && (
        <label className="flex items-start gap-2.5">
          <Checkbox checked={shared} onCheckedChange={(value) => setShared(value === true)} className="mt-0.5" />
          <span>Let Claude change shared files too<span className="block text-xs text-muted-foreground">This task was limited to {FORMAT_NAME[t.target_format].toLowerCase()}, so scripts, assets and work were read-only.</span></span>
        </label>
      )}
      <div className="flex flex-wrap gap-2">
        {approved.length > 0 && <Button disabled={!!busy} onClick={() => void send("approve-rules", { conflicts: approved }, "Rules saved. Claude continues")}><Check /> Approve and continue</Button>}
        <Button type="submit" variant={approved.length ? "outline" : "default"} disabled={!!busy || !text.trim()}>{label}</Button>
      </div>
    </form>
  );
}

const isGlobal = (file: string) => ["GLOBAL_RULES.md", "VISUAL_GUIDELINES.md", "AUDIO_GUIDELINES.md", "PRODUCTION_GUIDELINES.md", "CHARACTER_CONSISTENCY.md", "VIDEO_FORMAT_GUIDELINES.md"].includes(file.split("/").at(-1)!);

function Answers({ answers }: { answers: Answer[] }) {
  return (
    <div role="region" aria-label="Your decisions"><Section title="Your decisions">
      <Panel><ol>
        {answers.map((a, i) => (
          <li key={i} className="space-y-2 border-b p-4 last:border-0">
            <Fold title={`Claude asked after attempt ${a.attempt}`} className="text-muted-foreground">
              {a.asked.summary}
              {!!a.asked.questions?.length && <ul className="mt-2 list-disc pl-5">{a.asked.questions.map((q, n) => <li key={n}>{q}</li>)}</ul>}
              {a.asked.rule_conflicts?.map((c, n) => <p key={n} className="mt-2">{c.rule_file}: {c.conflict} Proposed change: {c.proposed_change}</p>)}
            </Fold>
            <p className="max-h-72 max-w-[80ch] overflow-y-auto break-words whitespace-pre-wrap">{a.message}</p>
            <p className="text-xs text-muted-foreground">You answered {exact(a.at)}</p>
          </li>
        ))}
      </ol></Panel>
    </Section></div>
  );
}

function Decision({ t }: { t: TaskDetail }) {
  const conflicts = t.result?.rule_conflicts ?? [];
  const questions = t.result?.questions ?? [];
  const answered = t.follow_ups.length > 0;
  const [refused, setRefused] = useState<number[]>([]);
  const savable = conflicts.flatMap((c, i) => (c.edits?.length ? [i] : []));
  const approved = savable.filter((i) => !refused.includes(i));
  return (
    <section className="space-y-4 rounded-lg border border-attention/40 bg-attention/8 p-5" aria-label="Your decision">
      <h2 className="font-medium">{conflicts.length ? "The request conflicts with your rules" : t.outcome === "partial" ? "Only part of the work is done" : "Claude needs a decision from you"}</h2>
      {conflicts.map((c, i) => (
        <div key={i} className="space-y-3 border-t border-attention/25 pt-3">
          <Facts items={[["Rule", <>{c.rule} <span className="text-muted-foreground">({c.rule_file})</span></>], ["Conflict", c.conflict], ["Change that would be needed", c.proposed_change]]} />
          {c.edits?.map((e, n) => (
            <div key={n} className="max-h-72 overflow-y-auto rounded border bg-background p-3 font-mono text-xs break-words whitespace-pre-wrap">
              {e.find ? <><p className="text-muted-foreground">Now</p><p className="line-through decoration-muted-foreground/60">{e.find}</p></> : <p className="text-muted-foreground">Added at the end</p>}
              {e.replace ? <>{e.find && <p className="mt-2 text-muted-foreground">New</p>}<p>{e.replace}</p></> : <p className="mt-2 text-muted-foreground">This text is deleted.</p>}
            </div>
          ))}
          {!answered && savable.includes(i) && (
            <label className="flex items-start gap-2.5">
              <Checkbox checked={!refused.includes(i)} onCheckedChange={(on) => setRefused(on ? refused.filter((n) => n !== i) : [...refused, i])} className="mt-0.5" />
              <span>Save this change in {c.rule_file}{isGlobal(c.rule_file) && <span className="block text-xs text-attention">This is a global rule. It applies to every project.</span>}</span>
            </label>
          )}
        </div>
      ))}
      {questions.length > 0 && <ul className="list-disc space-y-1 pl-5">{questions.map((q, i) => <li key={i}>{q}</li>)}</ul>}
      {conflicts.length > 0 && !answered && (
        <p className="text-muted-foreground">
          Claude did not change any rule. {savable.length > 0 && "“Approve and continue” saves the chosen changes as new versions, and Claude goes on. "}
          {savable.length > 0 ? "You can also edit" : "To allow the request, edit"} the rule under <Link className="underline" href={`/project?id=${t.project_id}&tab=rules`}>project rules</Link> or <Link className="underline" href="/rules">global rules</Link>, then answer below. Otherwise say what to do instead.
        </p>
      )}
      {answered ? <p className="text-muted-foreground">You answered this in <Link className="underline" href={`/task?id=${t.follow_ups.at(-1)}`}>task {t.follow_ups.at(-1)}</Link>.</p> : <Reply t={t} label="Send answer" hint="Claude goes on with this task where it stopped, with the rules as they are then." approved={approved} />}
    </section>
  );
}

function PlanSummary({ t }: { t: TaskDetail }) {
  const questions = t.status === "needs_input" ? [] : t.result!.questions ?? []; // otherwise they are part of the decision
  return (
    <Section title="Approach">
      <Panel className="space-y-3 p-5">
        <Fold title="Summary">{t.result!.summary}</Fold>
        {questions.length > 0 && <div><p className="text-muted-foreground">Open questions. Answer them with “Change the plan”, or start as it is.</p><ul className="mt-1 list-disc space-y-1 pl-5">{questions.map((q, i) => <li key={i}>{q}</li>)}</ul></div>}
      </Panel>
    </Section>
  );
}

function Result({ t }: { t: TaskDetail }) {
  const r = t.result!;
  return (
    <Section title="Result">
      <Panel className="space-y-4 p-5">
        <p className="max-w-[80ch] whitespace-pre-wrap">{r.summary}</p>
        {r.scope && <p className="max-w-[80ch] whitespace-pre-wrap text-muted-foreground">Extent: {r.scope}</p>}
        <div className="grid gap-6 border-t pt-4 md:grid-cols-2">
          <div>
            <h3 className="mb-2 text-muted-foreground">Checked by the app</h3>
            <ul className="space-y-1.5">
              {t.checks?.map((c, i) => <li key={i} className="flex gap-2">{c.ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-label="Passed" /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-label="Failed" />}<span className="min-w-0 break-words"><span className="font-medium">{c.name}</span>: {c.detail}</span></li>)}
            </ul>
          </div>
          <div>
            <h3 className="mb-2 text-muted-foreground">Consistency check reported by Claude</h3>
            <p>{r.consistency?.checked ? r.consistency.notes || "Done." : "Claude did not compare the output with the rules."}</p>
            {!!r.consistency?.issues.length && <ul className="mt-2 list-disc space-y-1 pl-5 text-attention">{r.consistency.issues.map((x, i) => <li key={i}>{x}</li>)}</ul>}
            {!!r.rules_checked?.length && <p className="mt-2 text-xs text-muted-foreground">Rules applied: {r.rules_checked.map((n) => `${n}${t.rule_versions?.[n] ? ` (version ${t.rule_versions[n]})` : ""}`).join(", ")}</p>}
          </div>
        </div>
      </Panel>
    </Section>
  );
}

const CHANGE = { created: ["New", "text-success"], modified: ["Changed", "text-live"], deleted: ["Deleted", "text-destructive"] } as const;
function Files({ t }: { t: TaskDetail }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!t.outputs.length) return t.active ? null : <Section title="Files"><p className="text-muted-foreground">This task did not change any file.</p></Section>;
  return (
    <Section title={`Files (${t.outputs.length})`}>
      <Panel className="max-h-80 overflow-y-auto">
        <ul>{t.outputs.map((o) => (
          <li key={o.path} className="flex items-center gap-3 border-b px-4 py-2 last:border-0">
            <span className={cn("w-16 shrink-0 text-xs", CHANGE[o.change][1])}>{CHANGE[o.change][0]}</span>
            {o.asset_id ? <button type="button" onClick={() => setOpen(o.asset_id!)} className="min-w-0 truncate font-mono text-xs hover:underline">{o.path}</button> : <span className="min-w-0 truncate font-mono text-xs">{o.path}</span>}
            {o.size !== null && <span className="ml-auto text-xs whitespace-nowrap text-muted-foreground tabular-nums">{bytes(o.size)}</span>}
          </li>
        ))}</ul>
      </Panel>
      <AssetDialog id={open} onClose={() => setOpen(null)} />
    </Section>
  );
}

type LogPage = { attempt: number; attempts: number[]; entries: LogEntry[]; more: boolean };
const KIND: Record<string, string> = { error: "text-destructive", warning: "text-attention", phase: "text-live", message: "text-foreground", tool: "text-foreground", result: "text-muted-foreground", output: "text-muted-foreground" };

function Log({ t }: { t: TaskDetail }) {
  const [choice, setChoice] = useState<number | null>(null);
  const attempt = choice ?? Math.max(1, t.attempts);
  const attempts = Array.from({ length: Math.max(1, t.attempts) }, (_, i) => i + 1);
  return (
    <Section title="Execution log" action={attempts.length > 1 && (
      <div className="w-36"><NativeSelect size="sm" aria-label="Attempt" value={attempt} onChange={(e) => setChoice(Number(e.target.value) === t.attempts ? null : Number(e.target.value))}>{attempts.map((n) => <NativeSelectOption key={n} value={n}>Attempt {n}</NativeSelectOption>)}</NativeSelect></div>
    )}>
      <LogLines key={attempt} taskId={t.id} newest={t.task_ids?.at(-1) ?? t.id} attempt={attempt} />
    </Section>
  );
}

function LogLines({ taskId, newest, attempt }: { taskId: number; newest: number; attempt: number }) {
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const state = useRef({ last: -1, busy: false, again: false });
  const box = useRef<HTMLDivElement>(null);
  const follow = useRef(true);

  // Loads only what is new. Calls that arrive during a load are combined into one more load.
  const load = useCallback(async () => {
    const s = state.current;
    if (s.busy) { s.again = true; return; }
    s.busy = true;
    try {
      do {
        s.again = false;
        const page = await api<LogPage>(`/tasks/${taskId}/log${query({ attempt, after: s.last })}`);
        if (page.entries.length) {
          s.last = page.entries.at(-1)!.n;
          setEntries((old) => [...old, ...page.entries.filter((e) => !old.length || e.n > old.at(-1)!.n)]);
        }
        if (page.more) s.again = true;
      } while (s.again);
    } catch { /* the page already shows when the server is away; the next event loads again */ } finally {
      s.busy = false;
    }
  }, [taskId, attempt]);

  useEffect(() => { void load(); }, [load]);
  useLive(useCallback((event: LiveEvent) => {
    if (event.type === "hello" || event.type === "resync" || (event.task_id === newest && event.type !== "assets")) void load();
  }, [load, newest]));
  useEffect(() => { if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight; }, [entries]);

  return (
    <div
      ref={box} tabIndex={0} role="log" aria-label="Execution log" className="max-h-[32rem] min-h-20 overflow-y-auto rounded-lg border bg-sidebar p-3 font-mono text-xs leading-relaxed"
      onScroll={(e) => { const el = e.currentTarget; follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}
    >
      {!entries.length && <p className="p-1 text-muted-foreground">Nothing has been logged yet.</p>}
      {entries.map((e) => <Line key={e.n} e={e} />)}
    </div>
  );
}

function Line({ e }: { e: LogEntry }) {
  const long = e.detail || e.text.length > 400 || e.text.split("\n").length > 6;
  const first = e.kind === "tool" ? e.text : e.text.split("\n").slice(0, 6).join("\n").slice(0, 400);
  const body = <><span className="mr-3 text-muted-foreground/70 select-none">{time(e.at)}</span>{e.tool && <span className="mr-2 text-live">{e.tool}</span>}<span className={cn("break-words whitespace-pre-wrap", KIND[e.kind])}>{first}{long && e.kind !== "tool" && "…"}</span></>;
  if (!long) return <div className="px-1 py-0.5">{body}</div>;
  return (
    <details className="group px-1 py-0.5">
      <summary className="cursor-pointer list-none rounded hover:bg-accent/50"><ChevronRight className="mr-1 -ml-1 inline size-3 text-muted-foreground transition-transform group-open:rotate-90" aria-hidden />{body}</summary>
      <pre className="my-1 ml-20 max-h-80 overflow-auto rounded border bg-background p-2 whitespace-pre-wrap">{e.detail ?? e.text}{e.truncated && `\n[shortened: ${e.truncated} characters in total]`}</pre>
    </details>
  );
}

function Attempts({ t }: { t: TaskDetail }) {
  if (!t.executions.length) return null;
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-1 font-medium"><ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden /> Execution details</summary>
      <div className="mt-3 space-y-3">
        {t.executions.map((e) => (
          <Panel key={e.id} className="p-4">
            <h3 className="mb-3 font-medium">Attempt {e.attempt}{e.mode === "resume" && ", continued"}</h3>
            <Facts items={[
              ["Ended as", e.status], ["Exit code", e.exit_code], ["Started", exact(e.started_at)], ["Duration", e.ended_at && clock(seconds(e.started_at, e.ended_at))], ["Model", e.model], ["Claude Code", e.cli_version],
              ["Process", e.pid], ["Session", e.session_id && <code className="font-mono text-xs">{e.session_id}</code>], ["Turns", e.turns],
              ["Tokens", e.usage && Object.entries(e.usage).map(([k, v]) => `${k.replace(/_tokens$/, "").replaceAll("_", " ")} ${v.toLocaleString("en")}`).join(", ")],
              [e.mode === "resume" ? "Cost of the whole session so far, at API prices" : "Cost at API prices", e.cost_usd !== null && `$${e.cost_usd.toFixed(3)}`], ["Log file", e.log_file && <code className="font-mono text-xs">{e.log_file}</code>],
              ["Command", e.command && <code className="font-mono text-xs">{e.command.join(" ")}</code>], ["Error output", e.stderr && <pre className="max-h-40 overflow-auto font-mono text-xs whitespace-pre-wrap">{e.stderr}</pre>],
            ]} />
          </Panel>
        ))}
        {t.approvals.length > 0 && <Panel className="p-4"><h3 className="mb-2 font-medium">Permissions</h3><ul className="space-y-1.5">{t.approvals.map((a) => <li key={a.id}><span className="first-letter:uppercase inline-block">{a.status === "auto" ? "Approved automatically" : a.status}</span>: <code className="font-mono text-xs">{a.detail}</code></li>)}</ul></Panel>}
      </div>
    </details>
  );
}

export default function Page() {
  return <Suspense><TaskPage /></Suspense>;
}
