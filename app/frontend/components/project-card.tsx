"use client";

import Link from "next/link";
import { useState } from "react";
import { cn } from "cn";
import { Status } from "@/components/status";
import { posterUrl, thumbUrl, type Project } from "@/lib/api";
import { FORMAT_NAME, when } from "@/lib/format";

/** Cards with a thumbnail are as wide as it is; the others share the row in equal parts. */
export const ProjectCards = ({ projects }: { projects: Project[] }) => <ul className="flex flex-wrap gap-4">{projects.map((p) => <ProjectCard key={p.id} project={p} />)}</ul>;

function ProjectCard({ project: p }: { project: Project }) {
  const formats = p.formats.filter((f) => f.enabled);
  const [broken, setBroken] = useState<string | null>(null);
  const url = p.thumbnail && thumbUrl(p.thumbnail);
  const picture = url !== broken ? url : null;
  const size = p.thumbnail?.media;
  const active = p.active_tasks.find((t) => t.status !== "queued");
  return (
    <li className={picture ? "w-fit max-w-full min-w-52" : "w-full sm:w-[calc((100%-1rem)/2)] lg:w-[calc((100%-2rem)/3)]"}>
      <Link href={`/project?id=${p.id}`} className="flex h-full flex-col overflow-hidden rounded-lg border bg-card hover:border-foreground/25">
        <div className={cn("flex h-40 items-center justify-center gap-3 bg-background", !picture && "p-3")}>
          {picture ? <img src={picture} alt="" loading="lazy" onError={() => setBroken(picture)} style={size?.width && size.height ? { aspectRatio: `${size.width} / ${size.height}` } : undefined} className="h-full max-w-full object-contain" /> : formats.map((f) => (
            <div key={f.kind} className={`relative h-full overflow-hidden rounded border bg-black/40 ${f.kind === "long" ? "aspect-video min-w-0" : "aspect-[9/16]"}`}>
              {f.latest_video?.available && <img src={posterUrl(f.latest_video)} alt="" loading="lazy" className="size-full object-cover" />}
            </div>
          ))}
        </div>
        <div className={cn("flex flex-1 flex-col gap-2 border-t p-4", picture && "w-0 min-w-full")}>
          <h3 className="truncate font-medium">{p.name}</h3>
          <ul className="space-y-1 text-xs text-muted-foreground">
            {formats.map((f) => <li key={f.kind} className="flex justify-between gap-2"><span>{FORMAT_NAME[f.kind]}{f.latest_video && `, ${f.latest_video.kind === "final" ? "version" : "draft"} ${f.latest_video.version}`}</span><Status status={f.status} /></li>)}
          </ul>
          <p className="mt-auto truncate pt-1 text-xs text-muted-foreground">{active ? active.status_detail || "Claude is working" : `Last activity ${when(p.last_activity)}`}</p>
        </div>
      </Link>
    </li>
  );
}
