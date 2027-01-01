"use client";

import { ChevronRight, Folder, Pencil, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { cn } from "cn";
import { AssetGrid } from "@/components/assets";
import { Chats } from "@/components/chat";
import { Confirm, Empty, Fold, Loading, OpenFolder, OpenOutput, PageHeader, Panel, PathLine, Problem, Section } from "@/components/common";
import { Instruct } from "@/components/instruct";
import { ProjectForm } from "@/components/project-form";
import { ProjectThumbnail } from "@/components/project-thumbnail";
import { PlanSteps } from "@/components/plan";
import { RuleFiles } from "@/components/rules";
import { Status } from "@/components/status";
import { TaskList } from "@/components/tasks";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Player, VideoFormat, videoName } from "@/components/video";
import { api, query, type Asset, type FormatKind, type Location, type Project, type Revision, type Rule, type Task, type Video } from "@/lib/api";
import { bytes, clock, FORMAT_NAME, TASK_TYPES, when } from "@/lib/format";
import { refresh, reportError, useAction, useApi } from "@/lib/hooks";

const TABS = [["overview", "Overview"], ["chat", "Chat"], ["instructions", "Instructions"], ["rules", "Rules"], ["scripts", "Scripts & scenes"], ["assets", "Assets"], ["videos", "Videos"], ["tasks", "Tasks & logs"]] as const;

function Workspace() {
  const search = useSearchParams();
  const id = Number(search.get("id"));
  const tab = search.get("tab") ?? "overview";
  const { data: p, error, mutate } = useApi<Project>(id ? `/projects/${id}` : null);
  const [editing, setEditing] = useState(false);
  const top = useRef<HTMLDivElement>(null);
  const shown = useRef(tab);
  useLayoutEffect(() => {
    if (shown.current === tab) return;
    shown.current = tab;
    // The menu stays in view while scrolling. A page chosen from there starts at its top, not where the last one was left.
    if (top.current && top.current.getBoundingClientRect().top < 0) top.current.scrollIntoView();
  }, [tab]);
  if (!id) return <Empty>No project was chosen. <Link href="/projects" className="underline">See all projects.</Link></Empty>;
  if (error) return <Problem error={error} retry={() => mutate()} />;
  if (!p || p.id !== id) return <Loading rows={5} />;
  return (
    <>
      <PageHeader title={p.name} note={p.description && <Fold title="Description">{p.description}</Fold>}>
        {p.archived ? <span className="text-xs text-attention">Archived</span> : <Status status={p.status} />}
        <OpenOutput projectId={id} />
        <OpenFolder projectId={id} label="Project folder" />
        <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit</Button>
      </PageHeader>
      <div ref={top} className="scroll-mt-14 md:scroll-mt-0" aria-hidden />
      <nav aria-label="Project" className="-mt-2 mb-6 flex flex-wrap gap-x-5 border-b bg-background sm:sticky sm:top-14 sm:z-20 md:top-0">
        {TABS.map(([key, name]) => (
          <Link key={key} href={`/project?id=${id}&tab=${key}`} scroll={false} aria-current={tab === key ? "page" : undefined} className={cn("-mb-px border-b-2 border-transparent py-2.5 whitespace-nowrap text-muted-foreground hover:text-foreground", tab === key && "border-foreground text-foreground")}>{name}</Link>
        ))}
      </nav>
      {tab === "overview" && <Overview p={p} />}
      {tab === "chat" && <Chats key={id} project={p} />}
      {tab === "instructions" && <Instructions p={p} />}
      {tab === "rules" && <Rules p={p} />}
      {tab === "scripts" && <Scripts p={p} />}
      {tab === "assets" && <Assets p={p} />}
      {tab === "videos" && <Videos p={p} only={search.get("format") as FormatKind | null} />}
      {tab === "tasks" && <Tasks p={p} />}
      <EditProject p={p} open={editing} onClose={() => setEditing(false)} />
    </>
  );
}

function Overview({ p }: { p: Project }) {
  const formats = p.formats.filter((f) => f.enabled);
  return (
    <div className="space-y-8">
      {p.plan && <PlanSteps plan={p.plan} readOnly={p.stored || p.archived} />}
      {p.active_tasks.length > 0 && <Section title="Claude is working on"><TaskList tasks={p.active_tasks} /></Section>}
      <div className={cn("grid items-start gap-6", formats.length === 2 && "md:grid-cols-[minmax(0,1fr)_17rem]")}>
        {formats.map((f) => (
          <Section key={f.kind} title={FORMAT_NAME[f.kind]} action={<Status status={f.status} />} className={cn(formats.length === 1 && f.kind === "short" && "max-w-[17rem]", formats.length === 1 && f.kind === "long" && "max-w-3xl")}>
            {f.latest_video ? <Player video={f.latest_video} /> : (
              <div className={cn("grid place-items-center rounded-md border border-dashed p-4 text-center text-muted-foreground", f.kind === "long" ? "aspect-video" : "aspect-[9/16]")}>
                <span>No video yet.<br />{f.width} × {f.height}, {f.fps} fps</span>
              </div>
            )}
            {f.latest_video && (
              <p className="mt-2 text-xs text-muted-foreground">
                {videoName(f.latest_video)}, {f.latest_video.media.duration !== undefined && clock(f.latest_video.media.duration)}, {when(f.latest_video.created_at)}.{" "}
                <Link href={`/project?id=${p.id}&tab=videos&format=${f.kind}`} className="underline underline-offset-3 hover:text-foreground">All versions</Link>
              </p>
            )}
          </Section>
        ))}
      </div>
      <ProjectThumbnail project={p} />
      {p.last_task && !p.last_task.active && <Section title="Last task"><TaskList tasks={[p.last_task]} /></Section>}
      <Section title="Recent files" action={<Link href={`/project?id=${p.id}&tab=assets`} className="text-muted-foreground hover:text-foreground">All files</Link>}>
        {p.recent_files?.length ? <AssetGrid assets={p.recent_files} /> : <Empty>Files appear here as soon as Claude creates them.</Empty>}
      </Section>
      <div className="grid gap-5 md:grid-cols-2">
        <div className="min-w-0 space-y-1.5"><p className="text-muted-foreground">Finished videos are copied to</p><PathLine location={p.output} /></div>
        <div className="min-w-0 space-y-1.5"><p className="text-muted-foreground">Project folder with all working files</p><PathLine location={p.folder} /></div>
      </div>
    </div>
  );
}

function Instructions({ p }: { p: Project }) {
  const { data } = useApi<{ tasks: Task[] }>(`/tasks?project_id=${p.id}&limit=8`);
  return (
    <div className="grid items-start gap-8 lg:grid-cols-[minmax(0,1fr)_22rem]">
      {p.stored ? <Empty action={<Link href="/storage" className="underline">Open Storage</Link>}>This project is stored on another drive. You can watch and open everything. Move it back before you give new instructions.</Empty> : p.archived ? <Empty>This project is archived. Restore it with Edit before you give new instructions.</Empty> : <Panel className="p-5"><Instruct project={p} /></Panel>}
      <Section title="Earlier instructions">{data?.tasks.length ? <TaskList tasks={data.tasks} /> : <p className="text-muted-foreground">None yet.</p>}</Section>
    </div>
  );
}

function Rules({ p }: { p: Project }) {
  const { data, error } = useApi<{ global: Rule[]; project: Rule[] }>(`/projects/${p.id}/rules`);
  if (error) return <Problem error={error} />;
  if (!data) return <Loading />;
  return (
    <div className="space-y-8">
      <p className="max-w-[75ch] text-muted-foreground">Claude receives these rules with every task, in this order: global rules, project rules, scene instructions. A lower level can add detail but not override a higher one. Claude can read the files but cannot change them. If a request conflicts with a rule, the task stops and asks you.</p>
      <Section title="Project rules and scene instructions"><RuleFiles rules={data.project} base={`/projects/${p.id}/rules`} readOnly={p.stored} /></Section>
      <Section title="Global rules that apply here" action={<Link href="/rules" className="text-muted-foreground hover:text-foreground">Edit global rules</Link>}><RuleFiles rules={data.global} base="/rules/global" readOnly /></Section>
    </div>
  );
}

type Scene = Record<string, unknown>;
function Scripts({ p }: { p: Project }) {
  const { data, error } = useApi<{ files: Asset[]; scenes: Scene[]; problem: string | null }>(`/projects/${p.id}/scripts`);
  if (error) return <Problem error={error} />;
  if (!data) return <Loading />;
  const text = (value: unknown) => (value === undefined || value === null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value));
  return (
    <div className="space-y-8">
      <Section title="Scenes">
        {data.problem && <p className="mb-3 text-destructive">{data.problem}</p>}
        {data.scenes.length ? (
          <ol className="space-y-3">
            {data.scenes.map((s, i) => (
              <li key={i}>
                <Panel className="grid gap-x-6 gap-y-3 p-4 md:grid-cols-[11rem_minmax(0,1fr)_minmax(0,1fr)]">
                  <div>
                    <p className="font-medium">{text(s.title) || text(s.id) || `Scene ${i + 1}`}</p>
                    <p className="mt-0.5 text-xs text-muted-foreground">{[s.title && text(s.id), Number(s.duration) > 0 && `${text(s.duration)} s`, Array.isArray(s.formats) && s.formats.map((f) => FORMAT_NAME[f as FormatKind] ?? text(f)).join(", ")].filter(Boolean).join(", ")}</p>
                  </div>
                  <div><p className="text-xs text-muted-foreground">Narration</p><p className="whitespace-pre-wrap">{text(s.narration) || "None"}</p></div>
                  <div><p className="text-xs text-muted-foreground">Picture</p><p className="whitespace-pre-wrap">{text(s.visual) || "Not described"}</p></div>
                </Panel>
              </li>
            ))}
          </ol>
        ) : !data.problem && <Empty>The scene breakdown appears here when Claude has written it. To change a scene, send a scene revision.</Empty>}
      </Section>
      <Section title="Script and scene files">{data.files.length ? <AssetGrid assets={data.files} /> : <Empty>No scripts yet.</Empty>}</Section>
    </div>
  );
}

type Listing = { path: string; location: Location; folders: { name: string; path: string; files: number; size: number }[]; files: Asset[] };
function Assets({ p }: { p: Project }) {
  const [path, setPath] = useState("");
  const [sending, setSending] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const { data, error } = useApi<Listing>(`/projects/${p.id}/assets${query({ path })}`);
  const uploadable = !p.stored && /^(references|assets)(\/|$)/.test(path);
  const parts = path ? path.split("/") : [];
  async function upload(files: FileList) {
    let done = 0;
    for (const file of Array.from(files)) {
      setSending(file.name);
      try {
        await api(`/projects/${p.id}/files${query({ folder: path, name: file.name })}`, { method: "PUT", file });
        done += 1;
      } catch (problem) {
        reportError(problem);
      }
    }
    setSending("");
    if (input.current) input.current.value = "";
    if (done) toast.success(done === 1 ? "File added" : `${done} files added`);
    await refresh("/projects", "/assets");
  }
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Folder" className="flex flex-wrap items-center gap-1">
          {["Project", ...parts].map((name, i) => (
            <span key={i} className="flex items-center gap-1">
              {i > 0 && <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
              <button type="button" onClick={() => setPath(parts.slice(0, i).join("/"))} aria-current={i === parts.length ? "true" : undefined} className={cn("rounded px-1.5 py-1 hover:bg-accent", i === parts.length ? "font-medium" : "text-muted-foreground")}>{name}</button>
            </span>
          ))}
        </nav>
        <div className="flex gap-2">
          <OpenFolder projectId={p.id} path={path} />
          <input ref={input} type="file" multiple hidden onChange={(e) => e.target.files && void upload(e.target.files)} aria-label="Files to add" />
          <Button size="sm" disabled={!uploadable || !!sending} title={uploadable ? undefined : p.stored ? "This project is stored on another drive" : "Open references or assets first"} onClick={() => input.current?.click()}><Upload /> {sending ? `Adding ${sending}…` : "Add files"}</Button>
        </div>
      </div>
      {path.startsWith("references") && <p className="text-muted-foreground">Pictures and documents here tell Claude what characters, places and the style look like. Claude never changes them.</p>}
      {error ? <Problem error={error} /> : !data ? <Loading /> : (
        <>
          {data.folders.length > 0 && (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] gap-3">
              {data.folders.map((f) => (
                <li key={f.path}><button type="button" onClick={() => setPath(f.path)} className="flex w-full items-center gap-3 rounded-lg border bg-card px-3 py-2.5 text-left hover:border-foreground/25">
                  <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden /><span className="min-w-0"><span className="block truncate">{f.name}</span><span className="block text-xs text-muted-foreground">{f.files ? `${f.files} ${f.files === 1 ? "file" : "files"}, ${bytes(f.size)}` : "Empty"}</span></span>
                </button></li>
              ))}
            </ul>
          )}
          {data.files.length > 0 ? <AssetGrid assets={data.files} /> : !data.folders.length && <Empty>This folder is empty.</Empty>}
          <PathLine location={data.location} />
        </>
      )}
    </div>
  );
}

function Videos({ p, only }: { p: Project; only: FormatKind | null }) {
  const { data, error } = useApi<{ videos: Video[] }>(`/projects/${p.id}/videos`);
  if (error) return <Problem error={error} />;
  if (!data) return <Loading />;
  const kinds = p.formats.filter((f) => f.enabled || data.videos.some((v) => v.format === f.kind)).map((f) => f.kind);
  if (only) kinds.sort((a, b) => Number(b === only) - Number(a === only));
  return (
    <div className="space-y-10">
      {kinds.map((kind) => <Section key={kind} title={FORMAT_NAME[kind]}><VideoFormat kind={kind} videos={data.videos.filter((v) => v.format === kind)} /></Section>)}
    </div>
  );
}

function Tasks({ p }: { p: Project }) {
  const { data } = useApi<{ tasks: Task[]; total: number }>(`/tasks?project_id=${p.id}&limit=200`);
  const { data: revisions } = useApi<{ revisions: Revision[] }>(`/projects/${p.id}/revisions`);
  return (
    <div className="space-y-8">
      <Section title="Tasks">{!data ? <Loading /> : data.tasks.length ? <TaskList tasks={data.tasks} /> : <Empty>No task has been sent yet.</Empty>}</Section>
      {!!revisions?.revisions.length && (
        <Section title="Revision history">
          <Panel><ul>
            {revisions.revisions.map((r) => (
              <li key={r.id} className="space-y-1 border-b px-4 py-3 last:border-0">
                <div className="flex justify-between gap-3"><Link href={`/task?id=${r.task_id}`} className="font-medium hover:underline">Revision {r.number}: {TASK_TYPES[r.kind]}</Link><Status status={r.status} /></div>
                <Fold title="Instruction" className="text-muted-foreground">{r.instruction}</Fold>
                {!!r.answers?.length && <Fold title={r.answers.length === 1 ? "Your answer" : `Your ${r.answers.length} answers`} className="text-muted-foreground"><ol className="list-decimal space-y-2 pl-5">{r.answers.map((a, i) => <li key={i}>{a.message}</li>)}</ol></Fold>}
                {r.finished_at && <Fold title="Result" className="text-muted-foreground">{r.changed_files.length} {r.changed_files.length === 1 ? "file" : "files"} changed.{r.new_videos.length > 0 && ` New: ${r.new_videos.map((v) => `${FORMAT_NAME[v.format].toLowerCase()} version ${v.version}`).join(", ")}.`} {r.summary}</Fold>}
              </li>
            ))}
          </ul></Panel>
        </Section>
      )}
    </div>
  );
}

function EditProject({ p, open, onClose }: { p: Project; open: boolean; onClose: () => void }) {
  const router = useRouter();
  const { busy, run } = useAction();
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const save = (body: object, message: string) => run("save", async () => { await api(`/projects/${p.id}`, { method: "PATCH", body }); await refresh("/projects", "/overview"); onClose(); }, message);
  return (
    <>
      <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
        <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-xl">
          <DialogHeader><DialogTitle>Edit project</DialogTitle></DialogHeader>
          <ProjectForm initial={p} action="Save changes" busy={!!busy} onSubmit={(values) => save(values, "Project saved")} />
          <div className="flex gap-2 border-t pt-4">
            <Button variant="outline" disabled={!!busy} onClick={() => save({ archived: !p.archived }, p.archived ? "Project restored" : "Project archived")}>{p.archived ? "Restore from archive" : "Archive"}</Button>
            <Button variant="destructive" onClick={() => { onClose(); setDeleting(true); }}>Delete…</Button>
          </div>
        </DialogContent>
      </Dialog>
      <Confirm
        open={deleting} onClose={() => setDeleting(false)} title={`Delete “${p.name}”?`} action="Delete project" destructive disabled={typed !== p.name}
        onConfirm={() => void run("delete", async () => { await api(`/projects/${p.id}${query({ confirm: typed })}`, { method: "DELETE" }); await refresh("/projects", "/overview"); router.push("/projects"); }, "Project deleted")}
      >
        <p className="mb-3">The project disappears from the app. Its files are not erased: the folder moves to <code className="font-mono text-xs">projects/.trash</code>. Type the project name to confirm.</p>
        <Input aria-label="Project name" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={p.name} />
      </Confirm>
    </>
  );
}

export default function Page() {
  return <Suspense><Workspace /></Suspense>;
}
