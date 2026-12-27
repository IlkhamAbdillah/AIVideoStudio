"use client";

import { Check, ChevronRight, Copy, Download, File, FileText, Film, Folder, FolderOpen, FolderPlus, Image as ImageIcon, Music, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { cn } from "cn";
import { Confirm, Empty, Field, Loading, PageHeader, PathLine, Problem } from "@/components/common";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { api, query, type Location } from "@/lib/api";
import { bytes, when } from "@/lib/format";
import { refresh, reportError, useAction, useApi } from "@/lib/hooks";

type Entry = { path: string; name: string; kind: string; mime: string; size: number; text: boolean; updated_at: string; version: string; thumbnail: boolean };
type Listing = { path: string; location: Location; folders: { name: string; path: string; files: number; size: number }[]; files: Entry[] };
const ICONS = { image: ImageIcon, audio: Music, video: Film, document: FileText } as Record<string, typeof File>;
const url = (what: "content" | "preview", f: Entry, download = false) => `/api/library/${what}${query({ path: f.path, v: f.version, download })}`;

export default function GlobalLibrary() {
  const [path, setPath] = useState("");
  const [sending, setSending] = useState("");
  const [naming, setNaming] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [open, setOpen] = useState<Entry | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const { data, error, mutate } = useApi<Listing>(`/library${query({ path })}`);
  const { busy, run } = useAction();
  const parts = path ? path.split("/") : [];
  const [dragged, setDragged] = useState<string | null>(null); // the entry of the library that is being dragged
  const [over, setOver] = useState<string | null>(null); // the folder below the pointer
  const accepts = (event: React.DragEvent, folder: string) =>
    dragged === null ? event.dataTransfer.types.includes("Files") : dragged.split("/").slice(0, -1).join("/") !== folder && !`${folder}/`.startsWith(`${dragged}/`);
  /** Makes an element a folder on which entries of the library and files of the computer can be dropped. */
  const dropOn = (folder: string) => ({
    onDragOver: (event: React.DragEvent) => {
      event.stopPropagation();
      if (!accepts(event, folder)) return setOver(null);
      event.preventDefault();
      event.dataTransfer.dropEffect = dragged === null ? "copy" : "move";
      setOver(folder);
    },
    onDragLeave: (event: React.DragEvent) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(null);
    },
    onDrop: (event: React.DragEvent) => {
      event.preventDefault();
      event.stopPropagation();
      setOver(null);
      setDragged(null);
      if (!accepts(event, folder)) return;
      if (dragged !== null) return void move(dragged, folder);
      const items = Array.from(event.dataTransfer.items).filter((i) => i.kind === "file");
      const files = items.filter((i) => !i.webkitGetAsEntry()?.isDirectory).flatMap((i) => i.getAsFile() ?? []);
      if (files.length < items.length) toast.error("Whole folders cannot be added here.", { description: "Make the folder first, then drop its files. Or copy it with Open folder." });
      if (files.length) void upload(files, folder);
    },
  });
  const draggable = (entry: string) => ({
    draggable: true,
    onDragStart: (event: React.DragEvent) => {
      event.dataTransfer.setData("text/plain", `global_library/${entry}`);
      event.dataTransfer.effectAllowed = "move";
      setDragged(entry);
    },
    onDragEnd: () => { setDragged(null); setOver(null); },
  });
  const target = (folder: string) => over === folder && "border-live bg-live/8 ring-2 ring-live/40";
  const move = (entry: string, folder: string) => run("move", async () => {
    const { named_in } = await api<{ named_in: string[] }>("/library/move", { body: { path: entry, folder } });
    toast.success(`Moved to ${folder || "Library"}`);
    if (named_in.length) toast.warning("Rules still use the old reference", { description: `Change it in ${named_in.join(", ")}.`, duration: 15_000 });
    await refresh("/library");
  });
  async function upload(files: File[], folder: string) {
    let done = 0;
    for (const file of files) {
      setSending(file.name);
      try {
        await api(`/library/files${query({ folder, name: file.name })}`, { method: "PUT", file });
        done += 1;
      } catch (problem) {
        reportError(problem);
      }
    }
    setSending("");
    if (done) toast.success(done === 1 ? "File added" : `${done} files added`);
    await refresh("/library");
  }
  const remove = (target: string) => run("remove", async () => {
    await api(`/library/entries${query({ path: target })}`, { method: "DELETE" });
    setOpen(null);
    if (target === path) setPath(parts.slice(0, -1).join("/")); else await refresh("/library");
  }, "Moved to the trash of the library");
  return (
    <>
      <PageHeader title="Global library" note={<>Characters, places, sounds and other material for all projects. Claude can use it in every project but never changes it. Music and sound effects that Claude makes are added to the audio folder. To make a rule about an entry, copy its reference and paste it into the <Link href="/rules" className="underline underline-offset-3 hover:text-foreground">global rules</Link>.</>} />
      <div className={cn("min-h-[60dvh] space-y-5 rounded-lg", dragged === null && over === path && "outline-2 outline-offset-8 outline-live/60 outline-dashed")} {...dropOn(path)}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <nav aria-label="Folder" className="flex flex-wrap items-center gap-1">
            {["Library", ...parts].map((name, i) => (
              <span key={i} className="flex items-center gap-1">
                {i > 0 && <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
                <button type="button" {...(i < parts.length ? dropOn(parts.slice(0, i).join("/")) : {})} onClick={() => setPath(parts.slice(0, i).join("/"))} aria-current={i === parts.length ? "true" : undefined} className={cn("rounded px-1.5 py-1 hover:bg-accent", i === parts.length ? "font-medium" : ["text-muted-foreground", target(parts.slice(0, i).join("/"))])}>{name}</button>
              </span>
            ))}
          </nav>
          <div className="flex flex-wrap gap-2">
            {path && <Reference path={`${path}/`} />}
            {path && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => setRemoving(path)}><Trash2 /> Remove folder</Button>}
            <Button size="sm" variant="outline" disabled={!!busy} onClick={() => run("open", () => api(`/library/open${query({ path })}`, { method: "POST" }), "Opened in the file manager")}><FolderOpen /> Open folder</Button>
            <Button size="sm" variant="outline" onClick={() => setNaming(true)}><FolderPlus /> New folder</Button>
            <input ref={input} type="file" multiple hidden onChange={(e) => {
              void upload(Array.from(e.target.files ?? []), path);
              e.target.value = ""; // so that the same file can be chosen again
            }} aria-label="Files to add" />
            <Button size="sm" disabled={!!sending} onClick={() => input.current?.click()}><Upload /> {sending ? `Adding ${sending}…` : "Add files"}</Button>
          </div>
        </div>
        {path === "characters" && <p className="max-w-[75ch] text-muted-foreground">Make one folder for each character, with pictures and a short text about who it is and what must never change.</p>}
        {error ? <Problem error={error} retry={() => { setPath(""); void mutate(); }} /> : !data ? <Loading /> : (
          <>
            {data.folders.length > 0 && (
              <ul className="grid grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] gap-3">
                {data.folders.map((f) => (
                  <li key={f.path} {...draggable(f.path)} {...dropOn(f.path)} className={cn(dragged === f.path && "opacity-50")}><button type="button" onClick={() => setPath(f.path)} className={cn("flex w-full items-center gap-3 rounded-lg border bg-card px-3 py-2.5 text-left hover:border-foreground/25", target(f.path))}>
                    <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden /><span className="min-w-0"><span className="block truncate">{f.name}</span><span className="block text-xs text-muted-foreground">{f.files ? `${f.files} ${f.files === 1 ? "file" : "files"}, ${bytes(f.size)}` : "Empty"}</span></span>
                  </button></li>
                ))}
              </ul>
            )}
            {data.files.length > 0 && (
              <ul className="grid grid-cols-[repeat(auto-fill,minmax(9.5rem,1fr))] gap-3">
                {data.files.map((f) => (
                  <li key={f.path} {...draggable(f.path)} className={cn(dragged === f.path && "opacity-50")}><button type="button" onClick={() => setOpen(f)} className="block w-full overflow-hidden rounded-lg border bg-card text-left hover:border-foreground/25">
                    <span className="relative grid h-28 place-items-center overflow-hidden bg-background"><Thumb key={f.version} file={f} /></span>
                    <span className="block px-3 py-2"><span className="block truncate" title={f.name}>{f.name}</span><span className="block truncate text-xs text-muted-foreground">{bytes(f.size)}, {when(f.updated_at)}</span></span>
                  </button></li>
                ))}
              </ul>
            )}
            {!data.folders.length && !data.files.length && <Empty>This folder is empty.</Empty>}
            <p className="text-muted-foreground">Drag a file or folder onto another folder to move it, or onto a name in the path above to move it up. Files from your computer can be dropped here too.</p>
            <PathLine location={data.location} />
          </>
        )}
      </div>
      <Dialog open={!!open} onOpenChange={(value) => !value && setOpen(null)}>
        <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-3xl">
          {open && (
            <>
              <DialogHeader><DialogTitle className="pr-8 break-all">{open.name}</DialogTitle><DialogDescription>{open.mime}, {bytes(open.size)}, {when(open.updated_at)}</DialogDescription></DialogHeader>
              <Preview file={open} />
              <div className="flex flex-wrap gap-2">
                <Reference path={open.path} />
                <a href={url("content", open, true)} className={buttonVariants({ size: "sm", variant: "outline" })}><Download /> Download</a>
                <Button size="sm" variant="outline" disabled={!!busy} onClick={() => setRemoving(open.path)}><Trash2 /> Remove</Button>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
      <NewFolder key={`${path}-${naming}`} open={naming} parent={path} onClose={() => setNaming(false)} onDone={setPath} />
      <Confirm open={removing !== null} onClose={() => setRemoving(null)} title={`Remove “${removing?.split("/").at(-1)}”?`} action="Remove" destructive onConfirm={() => void remove(removing!)}>
        It is moved to the hidden folder .trash in the library, so you can still get it back there. Rules that name it no longer find it.
      </Confirm>
    </>
  );
}

/** What a rule writes to name an entry of the library. */
function Reference({ path }: { path: string }) {
  const [done, setDone] = useState(false);
  const text = `global_library/${path}`;
  return (
    <Button size="sm" variant="outline" title={text} onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setDone(true);
        setTimeout(() => setDone(false), 1500);
      } catch {
        toast.error("The browser did not allow copying.", { description: text });
      }
    }}>{done ? <Check className="text-success" /> : <Copy />} Copy reference</Button>
  );
}

function NewFolder({ open, parent, onClose, onDone }: { open: boolean; parent: string; onClose: () => void; onDone: (path: string) => void }) {
  const [name, setName] = useState("");
  const { busy, run } = useAction();
  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>New folder</DialogTitle></DialogHeader>
        <form className="space-y-4" onSubmit={async (event) => {
          event.preventDefault();
          const made = await run("create", () => api<Listing>("/library/folders", { body: { path: [parent, name.trim().replaceAll("/", "-")].filter(Boolean).join("/") } }));
          if (made) { await refresh("/library"); onDone(made.path); onClose(); }
        }}>
          <Field label="Name"><Input required autoFocus maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="budi" /></Field>
          <Button type="submit" disabled={!!busy || !name.trim()}>Create folder</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Thumb({ file }: { file: Entry }) {
  const [failed, setFailed] = useState(false);
  const Icon = ICONS[file.kind] ?? File;
  if (!file.thumbnail || failed) return <Icon className="size-7 text-muted-foreground" aria-hidden />;
  return <img src={url("preview", file)} alt="" draggable={false} loading="lazy" onError={() => setFailed(true)} className={cn("absolute inset-0 size-full", file.kind === "audio" ? "object-fill p-3 opacity-80" : "object-contain")} />;
}

function Preview({ file }: { file: Entry }) {
  const { data, error } = useApi<{ text: string; truncated: boolean }>(file.text ? `/library/text${query({ path: file.path, v: file.version })}` : null);
  if (error) return <Problem error={error} />;
  if (file.text) return <pre className="max-h-[55dvh] min-h-24 overflow-auto rounded-md border bg-background p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap">{data?.text}{data?.truncated && "\n[Only the first megabyte is shown.]"}</pre>;
  if (file.kind === "image") return <img src={url("content", file)} alt={file.name} className="mx-auto max-h-[55dvh] rounded-md bg-black object-contain" />;
  if (file.kind === "video") return <video src={url("content", file)} controls playsInline preload="metadata" className="mx-auto max-h-[55dvh] w-full rounded-md bg-black" />;
  if (file.kind === "audio") return <audio src={url("content", file)} controls preload="metadata" className="w-full" />;
  return <p className="rounded-md border border-dashed p-6 text-muted-foreground">There is no preview for this type of file. Download it to open it.</p>;
}
