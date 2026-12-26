"use client";

import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { cn } from "cn";
import { Empty, Loading, PageHeader, Panel, Problem } from "@/components/common";
import { Pager } from "@/components/pager";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { query, type Activity } from "@/lib/api";
import { exact } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const SIZE = 100;
export default function ActivityLogs() {
  const [f, setF] = useState({ q: "", category: "", level: "", offset: 0 });
  const set = (change: Partial<typeof f>) => setF({ ...f, offset: 0, ...change });
  const { data, error, mutate } = useApi<{ items: Activity[]; total: number }>(`/activity${query({ ...useDeferredValue(f), limit: SIZE })}`);
  return (
    <>
      <PageHeader title="Activity logs" note="What happened in the app: projects, tasks, files, rules and permissions. The detailed log of a task is on its own page." />
      <div className="mb-5 flex flex-wrap gap-2">
        <Input type="search" placeholder="Search" aria-label="Search" value={f.q} onChange={(e) => set({ q: e.target.value })} className="w-56" />
        <div className="w-44"><NativeSelect aria-label="Category" value={f.category} onChange={(e) => set({ category: e.target.value })}>{[["", "All categories"], ["project", "Projects"], ["task", "Tasks"], ["file", "Files"], ["rule", "Rules"], ["security", "Permissions"], ["system", "System"]].map(([v, n]) => <NativeSelectOption key={v} value={v}>{n}</NativeSelectOption>)}</NativeSelect></div>
        <div className="w-44"><NativeSelect aria-label="Level" value={f.level} onChange={(e) => set({ level: e.target.value })}>{[["", "All levels"], ["warning", "Warnings"], ["error", "Errors"]].map(([v, n]) => <NativeSelectOption key={v} value={v}>{n}</NativeSelectOption>)}</NativeSelect></div>
      </div>
      <div className="space-y-5">
        {error ? <Problem error={error} retry={() => mutate()} /> : !data ? <Loading /> : data.items.length ? (
          <Panel><ul>
            {data.items.map((a) => (
              <li key={a.id} className="grid gap-x-4 border-b px-4 py-2 last:border-0 sm:grid-cols-[11rem_minmax(0,1fr)_auto]">
                <time className="text-xs leading-5 text-muted-foreground tabular-nums" dateTime={a.at}>{exact(a.at)}</time>
                <span className={cn("min-w-0 break-words", a.level === "error" && "text-destructive", a.level === "warning" && "text-attention")}>{a.message}</span>
                <span className="text-xs leading-5 text-muted-foreground">
                  {a.project_id && a.project_name && <Link href={`/project?id=${a.project_id}`} className="hover:underline">{a.project_name}</Link>}
                  {a.task_id && <>{a.project_name && ", "}<Link href={`/task?id=${a.task_id}`} className="hover:underline">task {a.task_id}</Link></>}
                </span>
              </li>
            ))}
          </ul></Panel>
        ) : <Empty>No entries.</Empty>}
        <Pager total={data?.total ?? 0} offset={f.offset} size={SIZE} onChange={(offset) => set({ offset })} />
      </div>
    </>
  );
}
