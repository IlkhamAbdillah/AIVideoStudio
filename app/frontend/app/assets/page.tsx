"use client";

import { useDeferredValue, useState } from "react";
import { AssetGrid } from "@/components/assets";
import { Empty, Loading, PageHeader, Problem } from "@/components/common";
import { Pager } from "@/components/pager";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { query, type Asset, type Project } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const SIZE = 60;
const KINDS = [["", "All types"], ["image", "Images"], ["audio", "Audio"], ["video", "Videos"], ["document", "Documents"], ["data,code", "Data and code"]];
const FOLDERS = [["", "All folders"], ["references", "References"], ["scripts", "Scripts"], ["assets", "Shared assets"], ["long_form", "Long-form"], ["shorts", "Short-form"], ["work", "Work files"]];

export default function Library() {
  const [f, setF] = useState({ q: "", kind: "", folder: "", project_id: "", sort: "newest", deleted: "", offset: 0 });
  const set = (change: Partial<typeof f>) => setF({ ...f, offset: 0, ...change });
  const { data, error, mutate } = useApi<{ assets: Asset[]; total: number }>(`/assets${query({ ...useDeferredValue(f), limit: SIZE })}`);
  const { data: projects } = useApi<{ projects: Project[] }>("/projects");
  const pick = (label: string, key: "kind" | "folder" | "project_id" | "sort" | "deleted", options: string[][]) => (
    <div className="w-40"><NativeSelect aria-label={label} value={f[key]} onChange={(e) => set({ [key]: e.target.value })}>{options.map(([value, name]) => <NativeSelectOption key={value} value={value}>{name}</NativeSelectOption>)}</NativeSelect></div>
  );
  return (
    <>
      <PageHeader title="Asset library" note="Every file of every project, as it is on disk." />
      <div className="mb-5 flex flex-wrap gap-2">
        <Input type="search" placeholder="Search file names" aria-label="Search file names" value={f.q} onChange={(e) => set({ q: e.target.value })} className="w-56" />
        {pick("Project", "project_id", [["", "All projects"], ...(projects?.projects.map((p) => [String(p.id), p.name]) ?? [])])}
        {pick("Type", "kind", KINDS)}
        {pick("Folder", "folder", FOLDERS)}
        {pick("Order", "sort", [["newest", "Newest first"], ["oldest", "Oldest first"], ["name", "By path"], ["largest", "Largest first"]])}
        {pick("State", "deleted", [["", "Existing files"], ["true", "Deleted files"]])}
      </div>
      <div className="space-y-5">
        {error ? <Problem error={error} retry={() => mutate()} /> : !data ? <Loading /> : data.assets.length ? <AssetGrid assets={data.assets} showProject /> : <Empty>No file matches.</Empty>}
        <Pager total={data?.total ?? 0} offset={f.offset} size={SIZE} onChange={(offset) => set({ offset })} />
      </div>
    </>
  );
}
