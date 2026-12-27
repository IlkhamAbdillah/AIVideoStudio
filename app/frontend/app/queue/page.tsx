"use client";

import { useState } from "react";
import { AutoApprove } from "@/components/approvals";
import { Empty, Loading, PageHeader, Problem, Section } from "@/components/common";
import { ComputerLoad } from "@/components/load";
import { Pager } from "@/components/pager";
import { TaskList } from "@/components/tasks";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { query, type Task } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const SIZE = 25;
export default function Queue() {
  const [state, setState] = useState("finished");
  const [offset, setOffset] = useState(0);
  const active = useApi<{ tasks: Task[] }>("/tasks?state=active&limit=100");
  const past = useApi<{ tasks: Task[]; total: number }>(`/tasks${query({ state, limit: SIZE, offset })}`);
  if (active.error) return <Problem error={active.error} retry={() => active.mutate()} />;
  return (
    <>
      <PageHeader title="Production queue" note="Tasks start in the order they were sent. Two tasks never change the same project files at the same time." />
      <div className="space-y-8">
        <Section title="Running and waiting">{!active.data ? <Loading rows={2} /> : active.data.tasks.length ? <TaskList tasks={active.data.tasks} showProject /> : <Empty>Nothing is waiting.</Empty>}</Section>
        <AutoApprove />
        <ComputerLoad />
        <Section title="History" action={<div className="w-52"><NativeSelect size="sm" aria-label="Show" value={state} onChange={(e) => { setState(e.target.value); setOffset(0); }}><NativeSelectOption value="finished">All ended tasks</NativeSelectOption><NativeSelectOption value="failed">Failed or needing a decision</NativeSelectOption></NativeSelect></div>}>
          <div className="space-y-4">
            {!past.data ? <Loading /> : past.data.tasks.length ? <TaskList tasks={past.data.tasks} showProject /> : <Empty>No tasks here.</Empty>}
            <Pager total={past.data?.total ?? 0} offset={offset} size={SIZE} onChange={setOffset} />
          </div>
        </Section>
      </div>
    </>
  );
}
