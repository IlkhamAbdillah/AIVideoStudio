"use client";

import { Cpu } from "lucide-react";
import Link from "next/link";
import type { Heavy } from "@/lib/api";
import { clock, time } from "@/lib/format";
import { useApi, useNow } from "@/lib/hooks";

/** Shown on every page while a task works the processor or the graphics card hard. */
export function HeavyWork() {
  const { data } = useApi<Heavy>("/heavy", { every: (latest) => (latest?.items.length ? 5000 : 0) });
  const items = data?.items ?? [];
  const now = useNow(items.length > 0);
  return (
    <div role="status" aria-label="Heavy work" className="space-y-3 empty:hidden">
      {items.map((i) => (
        <div key={`${i.kind}-${i.task_id}-${i.since}`} className="flex items-start gap-3 rounded-lg border border-live/35 bg-live/8 px-4 py-3">
          <Cpu className="mt-0.5 size-4 shrink-0 text-live" aria-hidden />
          <div className="min-w-0">
            <p className="font-medium">{i.kind === "gpu" ? "The graphics card is working hard" : "The processor is working hard"}. The computer may be slow.</p>
            <p className="mt-0.5 break-words text-muted-foreground tabular-nums">
              <Link href={`/task?id=${i.task_id}`} className="underline underline-offset-3 hover:text-foreground">Task {i.task_id}, {i.project_name}</Link>: {i.program}
              {i.cores !== null && ` uses about ${Math.round(i.cores)} of ${data!.total_cores} cores`}. Since {time(i.since)} ({clock(Math.max(0, now - new Date(i.since).getTime()) / 1000)}).
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}
