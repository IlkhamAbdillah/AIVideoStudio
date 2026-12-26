"use client";

import Link from "next/link";
import { Panel } from "@/components/common";
import { Status } from "@/components/status";
import type { Task } from "@/lib/api";
import { clock, FORMAT_NAME, seconds, TASK_TYPES, when } from "@/lib/format";
import { useNow } from "@/lib/hooks";

export function Elapsed({ task }: { task: Task }) {
  const now = useNow(task.active && task.status !== "queued");
  if (!task.started_at || task.status === "queued") return null;
  return <span className="tabular-nums">{clock(task.finished_at ? seconds(task.started_at, task.finished_at) : (now - new Date(task.started_at).getTime()) / 1000)}</span>;
}

export function TaskList({ tasks, showProject }: { tasks: Task[]; showProject?: boolean }) {
  return (
    <Panel>
      <ul>
        {tasks.map((t) => (
          <li key={t.id} className="border-b last:border-0">
            <Link href={`/task?id=${t.id}`} className="grid gap-x-4 gap-y-1 px-4 py-3 hover:bg-accent/60 sm:grid-cols-[minmax(0,1fr)_auto]">
              <div className="min-w-0">
                <p className="truncate font-medium">{t.instruction}</p>
                <p className="mt-0.5 truncate text-xs text-muted-foreground">
                  Task {t.id}{showProject && `, ${t.project_name}`}, {TASK_TYPES[t.type]}{t.revision ? ` ${t.revision}` : ""}, {FORMAT_NAME[t.target_format]}
                </p>
                {(t.active ? t.status_detail : t.error_message) && (
                  <p className={`mt-1 truncate text-xs ${t.active ? "text-foreground/80" : "text-destructive"}`}>{t.active ? t.status_detail : t.error_message}</p>
                )}
              </div>
              <div className="flex items-center gap-3 text-xs text-muted-foreground sm:flex-col sm:items-end sm:gap-1">
                <Status status={t.status} />
                <span>{t.active ? <Elapsed task={t} /> : when(t.finished_at ?? t.created_at)}</span>
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
