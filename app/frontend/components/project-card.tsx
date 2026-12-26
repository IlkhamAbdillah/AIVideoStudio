import Link from "next/link";
import { Status } from "@/components/status";
import { posterUrl, type Project } from "@/lib/api";
import { FORMAT_NAME, when } from "@/lib/format";

export function ProjectCard({ project: p }: { project: Project }) {
  const formats = p.formats.filter((f) => f.enabled);
  const active = p.active_tasks.find((t) => t.status !== "queued");
  return (
    <li className="min-w-0">
      <Link href={`/project?id=${p.id}`} className="flex h-full flex-col overflow-hidden rounded-lg border bg-card hover:border-foreground/25">
        <div className="flex h-36 items-center justify-center gap-3 bg-background p-3">
          {formats.map((f) => (
            <div key={f.kind} className={`relative h-full overflow-hidden rounded border bg-black/40 ${f.kind === "long" ? "aspect-video min-w-0" : "aspect-[9/16]"}`}>
              {f.latest_video?.available && <img src={posterUrl(f.latest_video)} alt="" loading="lazy" className="size-full object-cover" />}
            </div>
          ))}
        </div>
        <div className="flex flex-1 flex-col gap-2 border-t p-4">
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
