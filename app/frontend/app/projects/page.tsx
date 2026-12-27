"use client";

import { Plus } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Empty, Loading, PageHeader, Problem } from "@/components/common";
import { ProjectCard } from "@/components/project-card";
import { NewProject } from "@/components/project-form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Project } from "@/lib/api";
import { useApi } from "@/lib/hooks";

function Projects() {
  const [creating, setCreating] = useState(useSearchParams().get("new") === "1");
  const [archived, setArchived] = useState(false);
  const [search, setSearch] = useState("");
  const { data, error, mutate } = useApi<{ projects: Project[] }>(`/projects${archived ? "?archived=true" : ""}`);
  const shown = data?.projects.filter((p) => `${p.name} ${p.description}`.toLowerCase().includes(search.toLowerCase()));
  const create = <Button onClick={() => setCreating(true)}><Plus /> New project</Button>;
  return (
    <>
      <PageHeader title={archived ? "Archived projects" : "Projects"}>
        <Input type="search" placeholder="Search" aria-label="Search projects" value={search} onChange={(e) => setSearch(e.target.value)} className="w-44" />
        <Button variant="outline" onClick={() => setArchived(!archived)}>{archived ? "Active projects" : "Archive"}</Button>
        {create}
      </PageHeader>
      {error ? <Problem error={error} retry={() => mutate()} /> : !shown ? <Loading /> : shown.length ? (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{shown.map((p) => <ProjectCard key={p.id} project={p} />)}</ul>
      ) : <Empty action={!archived && !search && create}>{search ? "No project matches this search." : archived ? "No project is archived." : "There are no projects yet."}</Empty>}
      <NewProject open={creating} onOpenChange={setCreating} />
    </>
  );
}

export default function Page() {
  return <Suspense><Projects /></Suspense>;
}
