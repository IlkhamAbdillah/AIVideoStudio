"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { Empty, Loading, PageHeader, Panel, Problem, Section } from "@/components/common";
import { ProjectCard } from "@/components/project-card";
import { TaskList } from "@/components/tasks";
import { buttonVariants } from "@/components/ui/button";
import { Limits } from "@/components/usage";
import type { Project, Task, UsageLimits } from "@/lib/api";
import { useApi } from "@/lib/hooks";

type Overview = { active: Task[]; attention: Task[]; projects: Project[]; usage_limits: UsageLimits | null };

export default function Dashboard() {
  const { data, error, mutate } = useApi<Overview>("/overview");
  const create = <Link href="/projects?new=1" className={buttonVariants()}><Plus /> New project</Link>;
  if (error) return <Problem error={error} retry={() => mutate()} />;
  return (
    <>
      <PageHeader title="Dashboard">{create}</PageHeader>
      {!data ? <Loading rows={5} /> : !data.projects.length ? (
        <Empty action={create}>Create a project, choose long-form, short-form or both, and tell Claude what to make. You will see its work, its files and the finished videos here.</Empty>
      ) : (
        <div className="space-y-8">
          <Section title="Now" action={<Limits limits={data.usage_limits} />}>
            {data.active.length ? <TaskList tasks={data.active} showProject /> : <Panel className="px-4 py-3 text-muted-foreground">Nothing is running. Open a project to give Claude an instruction.</Panel>}
          </Section>
          {data.attention.length > 0 && <Section title="Needs your attention"><TaskList tasks={data.attention} showProject /></Section>}
          <Section title="Projects" action={<Link href="/projects" className="text-muted-foreground hover:text-foreground">All projects</Link>}>
            <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{data.projects.map((p) => <ProjectCard key={p.id} project={p} />)}</ul>
          </Section>
        </div>
      )}
    </>
  );
}
