"use client";

import { ImageUp } from "lucide-react";
import Link from "next/link";
import { useRef } from "react";
import { Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api, contentUrl, query, type Project } from "@/lib/api";
import { refresh, useAction } from "@/lib/hooks";

/** The picture that stands for a project. It is a normal file of the project, so removing the thumbnail keeps it. */
export function ProjectThumbnail({ project: p }: { project: Project }) {
  const { busy, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const picture = p.thumbnail;
  const choose = async (id: number | null) => {
    await api(`/projects/${p.id}`, { method: "PATCH", body: { thumbnail_asset_id: id } });
    await refresh("/projects", "/overview");
  };
  const upload = async (file: File) => {
    await run("upload", async () => {
      const added = await api<{ asset_id: number }>(`/projects/${p.id}/files${query({ folder: "assets/thumbnails", name: file.name })}`, { method: "PUT", file });
      await choose(added.asset_id);
    }, "Thumbnail saved");
    if (input.current) input.current.value = "";
  };
  return (
    <Section title="Thumbnail">
      <div className="flex flex-wrap items-center gap-4">
        {picture && <img src={`${contentUrl(picture)}?v=${picture.version}`} alt="Project thumbnail" className="max-h-44 max-w-full rounded-md border bg-black object-contain sm:max-w-80" />}
        <div className="min-w-0 flex-1 basis-60 space-y-3">
          <p className="text-muted-foreground">
            {picture ? <span className="break-all">{picture.path}</span> : <>Shown on the project card. Upload a picture, or open one in <Link href={`/project?id=${p.id}&tab=assets`} className="underline underline-offset-3 hover:text-foreground">Assets</Link> and choose “Use as thumbnail”.</>}
          </p>
          <div className="flex flex-wrap gap-2">
            <input ref={input} type="file" hidden accept=".png,.jpg,.jpeg,.webp,.gif,.avif,.bmp" aria-label="Thumbnail picture" onChange={(e) => e.target.files?.[0] && void upload(e.target.files[0])} />
            <Button size="sm" variant="outline" disabled={!!busy || p.stored} title={p.stored ? "This project is stored on another drive" : undefined} onClick={() => input.current?.click()}><ImageUp /> {busy === "upload" ? "Uploading…" : picture ? "Replace" : "Upload picture"}</Button>
            {picture && <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => run("remove", () => choose(null), "Thumbnail removed. The file stays in the project.")}>Remove</Button>}
          </div>
        </div>
      </div>
    </Section>
  );
}
