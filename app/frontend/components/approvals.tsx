"use client";

import { ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { api, type Approval } from "@/lib/api";
import { when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

/** Requests from running tasks. Shown on every page, because the task waits for the answer. */
export function Approvals() {
  const { data } = useApi<{ approvals: Approval[] }>("/approvals");
  const { busy, run } = useAction();
  const decide = (id: number, decision: "approve" | "deny") =>
    run(`${id}`, async () => { await api(`/approvals/${id}`, { body: { decision } }); await refresh("/approvals", "/tasks"); });
  return data?.approvals.map((a) => (
    <section key={a.id} role="alert" className="rounded-lg border border-attention/40 bg-attention/8 p-4">
      <div className="flex items-start gap-3">
        <ShieldQuestion className="mt-0.5 size-4 shrink-0 text-attention" aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 className="font-medium">Claude asks for your permission</h2>
          <p className="mt-0.5 text-muted-foreground">
            {a.reason} <Link href={`/task?id=${a.task_id}`} className="underline underline-offset-3 hover:text-foreground">Task {a.task_id}, {a.project_name}</Link>, {when(a.created_at)}
          </p>
          <pre className="mt-3 max-h-96 overflow-auto rounded-md border bg-background p-3 font-mono text-xs whitespace-pre-wrap">{a.detail}</pre>
          <div className="mt-3 flex gap-2">
            <Button size="sm" disabled={!!busy} onClick={() => decide(a.id, "approve")}>Allow once</Button>
            <Button size="sm" variant="outline" disabled={!!busy} onClick={() => decide(a.id, "deny")}>Do not allow</Button>
          </div>
        </div>
      </div>
    </section>
  ));
}
