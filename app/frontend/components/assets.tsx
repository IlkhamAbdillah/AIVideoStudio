"use client";

import { Braces, Download, File, FileCode, FileText, Film, Image as ImageIcon, ImageUp, Music } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { cn } from "cn";
import { CopyButton, Facts, Loading, OpenFolder, Problem } from "@/components/common";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { api, contentUrl, query, thumbUrl, type Asset, type AssetDetail } from "@/lib/api";
import { bytes, clock, exact, when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const ICONS = { image: ImageIcon, audio: Music, video: Film, document: FileText, data: Braces, code: FileCode } as Record<string, typeof File>;

function Thumb({ asset }: { asset: Asset }) {
  const [failed, setFailed] = useState<number | null>(null);
  const Icon = ICONS[asset.kind] ?? File;
  if (asset.thumbnail && failed !== asset.version) {
    return <img src={thumbUrl(asset)} alt="" loading="lazy" onError={() => setFailed(asset.version)} className={cn("absolute inset-0 size-full", asset.kind === "audio" ? "object-fill p-3 opacity-80" : "object-contain")} />;
  }
  return <Icon className="size-7 text-muted-foreground" aria-hidden />;
}

export function AssetGrid({ assets, showProject }: { assets: Asset[]; showProject?: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(9.5rem,1fr))] gap-3">
        {assets.map((a) => (
          <li key={a.id}>
            <button type="button" onClick={() => setOpen(a.id)} className="block w-full overflow-hidden rounded-lg border bg-card text-left hover:border-foreground/25">
              <span className="relative grid h-28 place-items-center overflow-hidden bg-background">
                <Thumb asset={a} />
                {a.media?.duration !== undefined && a.kind !== "image" && <span className="absolute right-1.5 bottom-1.5 rounded bg-black/75 px-1.5 text-xs text-white tabular-nums">{clock(a.media.duration)}</span>}
              </span>
              <span className="block px-3 py-2">
                <span className="block truncate" title={a.path}>{a.name}</span>
                <span className="block truncate text-xs text-muted-foreground" title={showProject ? a.project_name : undefined}>
                  {showProject ? a.project_name : `${bytes(a.size)}, ${when(a.updated_at)}`}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <AssetDialog id={open} onClose={() => setOpen(null)} />
    </>
  );
}

export function AssetDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  return (
    <Dialog open={id !== null} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-4xl">{id !== null && <AssetView key={id} id={id} />}</DialogContent>
    </Dialog>
  );
}

function AssetView({ id }: { id: number }) {
  const { data: a, error, mutate } = useApi<AssetDetail>(`/assets/${id}`);
  const [version, setVersion] = useState<number | undefined>();
  const { busy, run } = useAction();
  if (error) return <><DialogTitle>File</DialogTitle><Problem error={error} /></>;
  if (!a || a.id !== id) return <><DialogTitle>File</DialogTitle><Loading rows={2} /></>;
  const latest = a.versions.find((v) => v.available)?.number;
  const shown = version ?? (a.missing ? latest : undefined);
  const m = a.media;
  return (
    <>
      <DialogHeader>
        <DialogTitle className="pr-8 break-all">{a.name}</DialogTitle>
        <DialogDescription className="break-all">{a.project_name} / {a.folder || "top folder"}{a.missing && ". This file was deleted; kept versions can be restored."}</DialogDescription>
      </DialogHeader>
      {shown === undefined && a.missing ? <p className="text-muted-foreground">No version of this file was kept.</p> : <Preview asset={a} version={shown} />}
      <div className="grid gap-6 sm:grid-cols-2">
        <div className="min-w-0 space-y-4">
          <Facts items={[
            ["Type", a.mime], ["Size", bytes(a.size)], ["Dimensions", m?.width ? `${m.width} × ${m.height}` : null], ["Duration", m?.duration !== undefined && a.kind !== "image" ? clock(m.duration) : null],
            ["Changed", exact(a.updated_at)], ["Made by", a.task_id && <Link href={`/task?id=${a.task_id}`} className="underline underline-offset-3">Task {a.task_id}</Link>],
          ]} />
          {!a.missing && (
            <div className="flex flex-wrap gap-2">
              <a href={contentUrl(a, shown, true)} className={buttonVariants({ size: "sm", variant: "outline" })}><Download /> Download</a>
              {a.kind === "image" && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => run("thumbnail", async () => { await api(`/projects/${a.project_id}`, { method: "PATCH", body: { thumbnail_asset_id: a.id } }); await refresh("/projects", "/overview"); }, "Used as the thumbnail of the project")}><ImageUp /> Use as thumbnail</Button>}
              <OpenFolder projectId={a.project_id} path={a.path} label="Show file" />
              <CopyButton text={a.location.windows_path ?? a.location.path} />
            </div>
          )}
        </div>
        <div>
          <h3 className="mb-1.5 text-muted-foreground">Versions</h3>
          <ul className="max-h-48 overflow-y-auto rounded-lg border">
            {a.versions.map((v) => (
              <li key={v.number} className="flex items-center gap-2 border-b px-3 py-1.5 last:border-0">
                <button type="button" disabled={!v.available} onClick={() => setVersion(v.current ? undefined : v.number)} className={cn("flex-1 text-left hover:underline disabled:text-muted-foreground disabled:no-underline", (shown ?? a.version) === v.number && "font-medium")}>
                  {v.number}{v.current ? " (current)" : !v.available ? " (not kept)" : ""}
                </button>
                <span className="text-xs text-muted-foreground">{when(v.created_at)}</span>
                {!v.current && v.available && (
                  <Button size="xs" variant="ghost" disabled={!!busy} onClick={() => run("restore", async () => { const r = await api<{ path: string }>(`/assets/${a.id}/versions/${v.number}/restore`, { method: "POST" }); await mutate(); return r; }, "Restored as a new file next to the original")}>Restore copy</Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

function Preview({ asset: a, version }: { asset: Asset; version?: number }) {
  const url = contentUrl(a, version);
  if (a.text) return <TextPreview asset={a} version={version} />;
  if (a.kind === "image") return <img src={`${url}${url.includes("?") ? "&" : "?"}v=${a.version}`} alt={a.name} className="mx-auto max-h-[55dvh] rounded-md bg-black object-contain" />;
  if (a.kind === "video") return <video key={url} src={url} controls playsInline preload="metadata" className="mx-auto max-h-[55dvh] w-full rounded-md bg-black" />;
  if (a.kind === "audio") return <audio key={url} src={url} controls preload="metadata" className="w-full" />;
  if (a.mime === "application/pdf") return <iframe src={url} title={a.name} className="h-[55dvh] w-full rounded-md bg-white" />;
  return <p className="rounded-md border border-dashed p-6 text-muted-foreground">There is no preview for this type of file. Download it to open it.</p>;
}

function TextPreview({ asset: a, version }: { asset: Asset; version?: number }) {
  const { data, error } = useApi<{ text: string; truncated: boolean }>(`/assets/${a.id}/text${query({ version })}`);
  if (error) return <Problem error={error} />;
  let text = data?.text ?? "";
  if (a.name.endsWith(".json")) try { text = JSON.stringify(JSON.parse(text), null, 2); } catch { /* shown as it is */ }
  return (
    <div>
      <pre className="max-h-[55dvh] min-h-24 overflow-auto rounded-md border bg-background p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap">{text}</pre>
      {data?.truncated && <p className="mt-1 text-xs text-muted-foreground">Only the first megabyte is shown.</p>}
    </div>
  );
}
