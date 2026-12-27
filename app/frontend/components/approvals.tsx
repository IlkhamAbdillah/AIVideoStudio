"use client";

import { ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Confirm, Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { api, type Approval } from "@/lib/api";
import { when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

type Requests = { auto: boolean; approvals: Approval[] };

const AutoWarning = () => <>Claude’s requests to delete files, install software and run Blender scripts are then allowed without you, one program at a time. A Blender script on Windows can reach all your files. This applies at once, also to running tasks. Every request is listed on its task page.</>;

function useAuto() {
  const { busy, run } = useAction();
  const save = (value: boolean) => run("auto", async () => {
    await api("/settings", { method: "PUT", body: { values: { auto_approve: value }, confirm: value } });
    await refresh("/approvals", "/settings", "/tasks");
  }, value ? "Automatic approval is on" : "Automatic approval is off");
  return { busy: !!busy, save };
}

/** Requests from running tasks. Shown on every page, because the task waits for the answer. */
export function Approvals() {
  const { data } = useApi<Requests>("/approvals");
  const [asking, setAsking] = useState(false);
  const auto = useAuto();
  const { busy, run } = useAction();
  const decide = (id: number, decision: "approve" | "deny") =>
    run(`${id}`, async () => { await api(`/approvals/${id}`, { body: { decision } }); await refresh("/approvals", "/tasks"); });
  const source = (a: Approval) => <><Link href={`/task?id=${a.task_id}`} className="underline underline-offset-3 hover:text-foreground">Task {a.task_id}, {a.project_name}</Link>, {when(a.created_at)}</>;
  return (
    <>
      {data?.auto && data.approvals.length > 0 && (
        <Panel role="region" aria-label="Waiting programs" className="p-4">
          <h2 className="font-medium">{data.approvals.length === 1 ? "1 program waits" : `${data.approvals.length} programs wait`} for the one before to finish</h2>
          <p className="mt-0.5 text-muted-foreground">They are approved automatically, one at a time.</p>
          <ul className="mt-3 divide-y border-t">
            {data.approvals.map((a) => (
              <li key={a.id} className="flex items-start gap-3 pt-2.5 pb-2.5 last:pb-0">
                <details className="min-w-0 flex-1">
                  <summary className="cursor-pointer truncate font-mono text-xs">{a.detail.split("\n", 1)[0]}</summary>
                  <pre className="mt-2 max-h-96 overflow-auto rounded-md border bg-background p-3 font-mono text-xs whitespace-pre-wrap">{a.detail}</pre>
                  <p className="mt-2 text-xs text-muted-foreground">{source(a)}</p>
                </details>
                <Button size="sm" variant="outline" disabled={!!busy} onClick={() => decide(a.id, "deny")}>Do not allow</Button>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      {data && !data.auto && data.approvals.map((a) => (
        <section key={a.id} role="alert" className="rounded-lg border border-attention/40 bg-attention/8 p-4">
          <div className="flex items-start gap-3">
            <ShieldQuestion className="mt-0.5 size-4 shrink-0 text-attention" aria-hidden />
            <div className="min-w-0 flex-1">
              <h2 className="font-medium">Claude asks for your permission</h2>
              <p className="mt-0.5 text-muted-foreground">{a.reason} {source(a)}</p>
              <pre className="mt-3 max-h-96 overflow-auto rounded-md border bg-background p-3 font-mono text-xs whitespace-pre-wrap">{a.detail}</pre>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button size="sm" disabled={!!busy} onClick={() => decide(a.id, "approve")}>Allow once</Button>
                <Button size="sm" variant="outline" disabled={!!busy} onClick={() => decide(a.id, "deny")}>Do not allow</Button>
                <Button size="sm" variant="ghost" className="ml-auto" disabled={auto.busy} onClick={() => setAsking(true)}>Always approve automatically</Button>
              </div>
            </div>
          </div>
        </section>
      ))}
      <Confirm open={asking} onClose={() => setAsking(false)} title="Approve everything automatically?" action="Yes, approve automatically" onConfirm={() => void auto.save(true)}><AutoWarning /></Confirm>
    </>
  );
}

/** The switch for automatic approval on the production queue. */
export function AutoApprove() {
  const { data } = useApi<Requests>("/approvals");
  const [asking, setAsking] = useState(false);
  const { busy, save } = useAuto();
  if (!data) return null;
  return (
    <Panel className="p-4">
      <label className="flex items-start gap-3">
        <Switch checked={data.auto} disabled={busy} onCheckedChange={(value) => { if (value) setAsking(true); else void save(false); }} className="mt-0.5" />
        <span><span className="font-medium">Approve automatically</span><span className="block text-muted-foreground">Allows what Claude asks for, one program at a time: the next one starts when the one before has finished.</span></span>
      </label>
      <Confirm open={asking} onClose={() => setAsking(false)} title="Approve everything automatically?" action="Yes, approve automatically" onConfirm={() => void save(true)}><AutoWarning /></Confirm>
    </Panel>
  );
}
