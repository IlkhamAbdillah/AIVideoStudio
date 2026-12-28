"use client";

import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Confirm, Empty, Loading, Notice, PageHeader, Panel, PathLine, Problem, Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { api, type Cleanable, type Move, type ProjectStorage, type StorageOverview } from "@/lib/api";
import { bytes } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const GROUPS: Record<Cleanable["key"], [string, string]> = {
  drafts: ["Draft videos", "Test renders. Finished videos are not included."],
  frames: ["Animation frames", "Single pictures of animations. Changing such a scene later means rendering it again."],
  caches: ["Packages and caches", "For example node_modules. Claude asks to install them again when they are needed."],
  temporary: ["Temporary files of tasks", "Left over from ended tasks, outside the project folder. A task that you continue later can no longer use them."],
  versions: ["Earlier versions of files", "You can no longer go back to them. Current files and finished videos stay."],
};
const PHASE: Record<Move["phase"], string> = { counting: "Counting files", copying: "Copying", checking: "Checking the copy", finishing: "Removing the original", done: "Done" };

export default function StoragePage() {
  const [moving, setMoving] = useState(false);
  const { data, error, mutate } = useApi<StorageOverview>("/storage", { every: moving ? 1000 : 0 });
  const active = !!data?.projects.some((p) => p.move?.active);
  if (active !== moving) setMoving(active);
  if (error) return <Problem error={error} retry={() => mutate()} />;
  const disk = data?.disk;
  const spare = disk?.wsl_disk ? disk.wsl_disk.size - disk.wsl_disk.used : 0;
  return (
    <>
      <PageHeader title="Storage" note="See how large each project folder is, delete what is no longer needed, and keep projects you have finished on another drive." />
      {!data || !disk ? <Loading /> : (
        <div className="space-y-8">
          <Panel className="space-y-2 p-5">
            <p><span className="text-lg font-semibold tabular-nums">{bytes(disk.free)}</span> free{disk.drive && ` on ${disk.drive}`} <span className="text-muted-foreground">of {bytes(disk.total)}</span></p>
            {disk.wsl_disk && (
              <p className="max-w-[80ch] text-muted-foreground">
                <span title={disk.wsl_disk.path} className="underline decoration-dotted underline-offset-3">The Linux disk</span> takes {bytes(disk.wsl_disk.size)} on {disk.drive} and holds {bytes(disk.wsl_disk.used)}. It grows by itself but does not shrink.
                {spare > 5 * 1024 ** 3 && ` About ${bytes(spare)} can be returned to Windows. docs/GUIDE.md explains how, under “Shrink the Linux disk”.`}
              </p>
            )}
          </Panel>
          {data.store_problem && <Notice title="Projects cannot be moved to another drive now.">{data.store_problem} <Link href="/settings" className="underline">Change the output folder</Link></Notice>}
          <Section title="Projects">
            {data.projects.length ? <Panel><ul>{data.projects.map((p) => <Row key={p.id} p={p} overview={data} />)}</ul></Panel> : <Empty>There are no projects yet.</Empty>}
          </Section>
        </div>
      )}
    </>
  );
}

function Row({ p, overview }: { p: StorageOverview["projects"][number]; overview: StorageOverview }) {
  const [open, setOpen] = useState(false);
  const [asking, setAsking] = useState(false);
  const busy = !!p.move?.active;
  const { data, error, mutate } = useApi<ProjectStorage>(busy ? null : `/projects/${p.id}/storage`);
  const { busy: sending, run } = useAction();
  const cleanable = data?.cleanable.reduce((sum, c) => sum + c.size, 0) ?? 0;
  const move = (to: Move["to"]) => run("move", async () => { await api(`/projects/${p.id}/move`, { body: { to } }); await refresh("/storage"); });
  return (
    <li className="border-b px-4 py-3 last:border-0">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-52">
          <Link href={`/project?id=${p.id}`} className="font-medium hover:underline">{p.name}</Link>
          <p className="text-xs text-muted-foreground">{p.stored ? "Stored on another drive" : "In the workspace"}{p.archived && ", archived"}</p>
        </div>
        <div className="text-right tabular-nums">
          <p>{busy ? "" : data ? bytes(data.size) : error ? "Unknown" : "Measuring…"}</p>
          {!busy && !!data?.temporary && <p className="text-xs text-muted-foreground">and {bytes(data.temporary)} temporary files of tasks</p>}
        </div>
        {!p.stored && <Button size="sm" variant="outline" disabled={busy || !data?.cleanable.length} aria-expanded={open} onClick={() => setOpen(!open)}><ChevronRight className={open ? "rotate-90" : ""} /> Clean up{cleanable > 0 && ` (${bytes(cleanable)})`}</Button>}
        <Button size="sm" variant="outline" disabled={busy || !!sending || (!p.stored && !!overview.store_problem)} onClick={() => setAsking(true)}>{p.stored ? "Move back" : "Move to drive"}</Button>
      </div>
      {p.stored && <div className="mt-2"><PathLine location={p.folder} /></div>}
      {error && !busy && <div className="mt-3"><Problem error={error} retry={() => mutate()} /></div>}
      {p.move && (busy ? <Progress move={p.move} id={p.id} /> : p.move.error && <div className="mt-3"><Notice tone="attention" title="The project was not moved.">{p.move.error}</Notice></div>)}
      {open && !busy && !p.stored && data && <Clean id={p.id} name={p.name} groups={data.cleanable} onDone={() => { setOpen(false); void mutate(); }} />}
      <Confirm open={asking} onClose={() => setAsking(false)} title={p.stored ? `Move “${p.name}” back?` : `Move “${p.name}” to the drive?`} action={p.stored ? "Move back" : "Move"} onConfirm={() => void move(p.stored ? "workspace" : "storage")}>
        {p.stored ? <p>The files return to the workspace, and Claude can work on the project again.</p> : (
          <div className="space-y-2">
            <p>The whole project, {data && `${bytes(data.size)} in ${data.files.toLocaleString("en")} files, `}goes to:</p>
            <p className="font-mono text-xs break-all">{overview.store_folder.windows_path ?? overview.store_folder.path}</p>
            <p>You can still watch and open everything. For new instructions, move it back first. The original is removed only after the copy was checked.</p>
            {(data?.files ?? 0) > 5000 && <p className="text-attention">Many small files take long on a Windows drive. Clean up packages and frames first.</p>}
          </div>
        )}
      </Confirm>
    </li>
  );
}

function Progress({ move, id }: { move: Move; id: number }) {
  const { busy, run } = useAction();
  return (
    <div className="mt-3 space-y-2" role="status">
      <div className="flex items-center justify-between gap-3 text-xs">
        <span className="text-live">{PHASE[move.phase]}{move.total > 0 && `: ${bytes(move.done)} of ${bytes(move.total)}`}</span>
        <Button size="sm" variant="ghost" disabled={!!busy || move.phase === "finishing"} onClick={() => run("cancel", () => api(`/projects/${id}/move`, { method: "DELETE" }))}>Cancel</Button>
      </div>
      <progress className="h-1.5 w-full accent-live" max={move.total || 1} value={move.done} aria-label={PHASE[move.phase]} />
      <p className="text-xs text-muted-foreground">Everything is written once and read back once.</p>
    </div>
  );
}

function Clean({ id, name, groups, onDone }: { id: number; name: string; groups: Cleanable[]; onDone: () => void }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const [asking, setAsking] = useState(false);
  const { busy, run } = useAction();
  const picked = groups.filter((g) => chosen.includes(g.key));
  const size = picked.reduce((sum, g) => sum + g.size, 0);
  return (
    <div className="mt-3 space-y-3 rounded-lg border bg-background p-4">
      {groups.map((g) => (
        <div key={g.key} className="flex items-start gap-3">
          <Checkbox className="mt-0.5" aria-label={GROUPS[g.key][0]} checked={chosen.includes(g.key)} onCheckedChange={(on) => setChosen(on ? [...chosen, g.key] : chosen.filter((k) => k !== g.key))} />
          <details className="min-w-0 flex-1">
            <summary className="cursor-pointer"><span className="font-medium">{GROUPS[g.key][0]}</span>, {bytes(g.size)} in {g.files.toLocaleString("en")} {g.files === 1 ? "file" : "files"}<span className="block text-xs text-muted-foreground">{GROUPS[g.key][1]}</span></summary>
            <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
              {g.folders.map((f) => <li key={f.path} className="flex justify-between gap-3"><span className="min-w-0 truncate font-mono" title={f.path}>{f.path}</span><span className="whitespace-nowrap tabular-nums">{f.files} files, {bytes(f.size)}</span></li>)}
              {g.more_folders > 0 && <li>and {g.more_folders} more folders</li>}
            </ul>
          </details>
        </div>
      ))}
      <Button variant="destructive" disabled={!picked.length || !!busy} onClick={() => setAsking(true)}>Delete {picked.length > 0 && bytes(size)}</Button>
      <Confirm
        open={asking} onClose={() => setAsking(false)} title={`Delete these files of “${name}”?`} action="Delete for good" destructive
        onConfirm={() => void run("clean", async () => { await api(`/projects/${id}/cleanup`, { body: { items: Object.fromEntries(picked.map((g) => [g.key, g.digest])) } }); await refresh("/storage", "/projects"); onDone(); }, "Files deleted")}
      >
        <p>{picked.map((g) => GROUPS[g.key][0]).join(", ")}: {bytes(size)}. This cannot be undone.</p>
      </Confirm>
    </div>
  );
}
