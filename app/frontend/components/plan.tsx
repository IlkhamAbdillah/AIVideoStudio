"use client";

import { Cpu, Play, Square } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { cn } from "cn";
import { Fold, Panel, Section } from "@/components/common";
import { Status } from "@/components/status";
import { Button } from "@/components/ui/button";
import { api, type Plan, type PlanStep, type TaskDetail } from "@/lib/api";
import { refresh, useAction } from "@/lib/hooks";

const LOAD: Record<PlanStep["load"], string> = { light: "", cpu: "Heavy on the CPU", gpu: "Heavy on the GPU", cpu_and_gpu: "Heavy on the CPU and GPU" };
const ENDED = ["completed", "failed", "cancelled", "needs_input"];

/** The steps of a production. The user starts the next one, or everything up to a chosen one. */
export function PlanSteps({ plan, readOnly }: { plan: Plan; readOnly?: boolean }) {
  const { busy, run } = useAction();
  const router = useRouter();
  const next = plan.next;
  const current = next === null ? undefined : plan.steps[next - 1];
  const working = !!current?.status && !ENDED.includes(current.status);
  const waits = current?.status === "needs_input";
  const until = working ? Math.max(plan.until ?? 0, next!) : null; // the last step that starts without another click
  const fixed = readOnly || !!plan.replaced_by || next === null || waits;
  const start = (step: number) => run("start", async () => {
    const task = await api<TaskDetail>(`/tasks/${plan.task_id}/plan/start`, { body: { until: step } });
    await refresh("/tasks", "/projects", "/overview");
    if (!working) router.push(`/task?id=${task.id}`);
  }, step === next ? `Step ${step} started` : `Claude will work up to step ${step}`);
  const stop = () => run("stop", async () => { await api(`/tasks/${plan.task_id}/plan/stop`, { method: "POST" }); await refresh("/tasks", "/projects"); }, "Later steps wait for you");
  const done = plan.steps.filter((s) => s.status === "completed").length;
  return (
    <Section title="Plan" action={<span className="text-muted-foreground tabular-nums">{done} of {plan.steps.length} steps done</span>}>
      {plan.replaced_by && <p className="mb-3 text-muted-foreground">This plan was replaced by the one in <Link className="underline" href={`/task?id=${plan.replaced_by}`}>task {plan.replaced_by}</Link>.</p>}
      <Panel>
        <ol>
          {plan.steps.map((s) => (
            <li key={s.number} aria-label={`Step ${s.number}`} className="grid gap-x-6 gap-y-3 border-b p-4 last:border-0 sm:grid-cols-[minmax(0,1fr)_auto]">
              <div className="min-w-0">
                <h3 className={cn("font-medium", s.status === "completed" && "text-muted-foreground")}>
                  <Fold title={`${s.number}. ${s.title}`}>
                    <div className="space-y-2 font-normal">
                      <p>{s.work}</p>
                      {s.result && <p><span className="text-foreground">Result:</span> {s.result}</p>}
                      {LOAD[s.load] && s.load_note && <p><span className="text-foreground">{LOAD[s.load]}:</span> {s.load_note}</p>}
                    </div>
                  </Fold>
                </h3>
                {LOAD[s.load] && <p className="mt-1 flex items-center gap-1.5 pl-5 text-xs text-muted-foreground"><Cpu className="size-3.5 shrink-0" aria-hidden />{LOAD[s.load]}</p>}
              </div>
              <div className="flex flex-wrap items-start gap-2 sm:w-44 sm:flex-col sm:items-end">
                {s.status && s.task_id ? <Link href={`/task?id=${s.task_id}`} className="underline-offset-3 hover:underline"><Status status={s.status} /></Link>
                  : until !== null && s.number <= until ? <span className="text-xs text-muted-foreground">Starts after step {s.number - 1}</span> : null}
                {!fixed && s.number === next && !working && <Button size="sm" disabled={!!busy} onClick={() => start(s.number)}><Play /> {s.status ? "Continue" : "Start"} step {s.number}</Button>}
                {!fixed && s.number > (until ?? next!) && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => start(s.number)}>Run up to step {s.number}</Button>}
                {!readOnly && working && s.number === next && until! > next && <Button size="sm" variant="outline" disabled={!!busy} onClick={stop}><Square /> Stop after this step</Button>}
                {!readOnly && waits && s.number === next && <Link href={`/task?id=${s.task_id}`} className="text-xs underline underline-offset-3">Answer to go on</Link>}
              </div>
            </li>
          ))}
        </ol>
      </Panel>
    </Section>
  );
}
