"use client";

import { Download, Film, Play } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { cn } from "cn";
import { CopyButton, Facts, Notice, OpenFolder, OpenOutput, Panel } from "@/components/common";
import { buttonVariants } from "@/components/ui/button";
import { posterUrl, streamUrl, type FormatKind, type Video } from "@/lib/api";
import { bytes, clock, exact, FORMAT_NAME, when } from "@/lib/format";

export const videoName = (v: Video) => `${v.kind === "final" ? "Version" : "Draft"} ${v.version}`;

/** Keeps the shape of the format, whether or not a video exists yet. */
export function Frame({ kind, children, className }: { kind: FormatKind; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("relative overflow-hidden rounded-md bg-black", kind === "long" ? "aspect-video w-full" : "mx-auto aspect-[9/16] w-full", className)}>{children}</div>
  );
}

export function Player({ video, className }: { video: Video; className?: string }) {
  const [broken, setBroken] = useState(false);
  if (!video.available) return <Notice tone="attention" title="The file of this version no longer exists.">{video.path}</Notice>;
  return (
    <div className="space-y-2">
      <Frame kind={video.format} className={className}>
        {/* The key makes the player start over when another version is chosen. */}
        <video
          key={video.id} controls playsInline preload="metadata" poster={posterUrl(video)} src={streamUrl(video)} onError={() => setBroken(true)}
          className="size-full object-contain" aria-label={`${FORMAT_NAME[video.format]}, ${videoName(video)}`}
        />
      </Frame>
      {(broken || video.playback_problem) && (
        <Notice tone="attention" title="This browser may not be able to play this file.">{video.playback_problem ?? "Download it and open it in a video player."}</Notice>
      )}
    </div>
  );
}

export function Poster({ video, href }: { video: Video; href: string }) {
  return (
    <Link href={href} className="group block rounded-md" aria-label={`Watch ${video.project_name}, ${FORMAT_NAME[video.format]} ${videoName(video)}`}>
      <div className="relative h-44 overflow-hidden rounded-md bg-black">
        {video.available && <img src={posterUrl(video)} alt="" loading="lazy" className="size-full object-contain" />}
        <span className="absolute inset-0 grid place-items-center bg-black/0 transition-colors group-hover:bg-black/35">
          <Play className="size-8 fill-white text-white opacity-0 drop-shadow transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden />
        </span>
        {video.media.duration !== undefined && <span className="absolute right-2 bottom-2 rounded bg-black/75 px-1.5 py-0.5 text-xs text-white tabular-nums">{clock(video.media.duration)}</span>}
      </div>
    </Link>
  );
}

/** One format: the chosen version, its facts, and every earlier version. */
export function VideoFormat({ kind, videos }: { kind: FormatKind; videos: Video[] }) {
  const [chosen, setChosen] = useState<number | null>(null);
  const finals = videos.filter((v) => v.kind === "final");
  const drafts = videos.filter((v) => v.kind === "render");
  const video = videos.find((v) => v.id === chosen) ?? finals[0] ?? drafts[0];
  if (!video) {
    return (
      <Panel className="grid place-items-center gap-2 p-8 text-center text-muted-foreground">
        <Film className="size-6" aria-hidden />
        <p>No {FORMAT_NAME[kind].toLowerCase()} video yet.</p>
      </Panel>
    );
  }
  const m = video.media;
  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_19rem]">
      <div className={cn(kind === "short" && "mx-auto w-full max-w-[21rem]")}><Player video={video} /></div>
      <div className="min-w-0 space-y-5">
        <div>
          <p className="mb-2 font-medium">{videoName(video)}{video.latest && video.kind === "final" && <span className="ml-2 text-xs font-normal text-success">Latest</span>}</p>
          <Facts items={[
            ["Duration", m.duration !== undefined ? clock(m.duration) : null], ["Resolution", `${m.width} × ${m.height}`], ["Aspect ratio", m.aspect], ["Frame rate", m.fps ? `${m.fps} fps` : null],
            ["File size", bytes(video.size)], ["Codecs", [m.video_codec, m.audio_codec].filter(Boolean).join(", ")], ["Created", exact(video.created_at)],
            ["Made by", video.task_id && <Link className="underline underline-offset-3" href={`/task?id=${video.task_id}`}>Task {video.task_id}</Link>],
            ["Project file", <span key="f" className="font-mono text-xs">{video.path}</span>],
            ["Output copy", video.kind === "final" && (video.exported ? <span key="o" className="font-mono text-xs break-all">{video.exported.windows_path ?? video.exported.path}</span> : "Not copied yet")],
          ]} />
          <div className="mt-4 flex flex-wrap gap-2">
            <a href={streamUrl(video, true)} className={buttonVariants({ size: "sm", variant: "outline" })}><Download /> Download</a>
            {video.exported ? <OpenOutput videoId={video.id} label="Show file" /> : <OpenFolder projectId={video.project_id} path={video.path} label="Show file" />}
            <CopyButton text={(video.exported ?? video.location).windows_path ?? (video.exported ?? video.location).path} />
          </div>
        </div>
        {[["Finished versions", finals], ["Drafts", drafts]].map(([title, list]) => (list as Video[]).length > 0 && (
          <div key={title as string}>
            <h3 className="mb-1.5 text-muted-foreground">{title as string}</h3>
            <ul className="max-h-64 overflow-y-auto rounded-lg border">
              {(list as Video[]).map((v) => (
                <li key={v.id} className="border-b last:border-0">
                  <button type="button" onClick={() => setChosen(v.id)} aria-pressed={v.id === video.id} className={cn("flex w-full items-center justify-between gap-3 px-3 py-2 text-left hover:bg-accent", v.id === video.id && "bg-accent")}>
                    <span>{videoName(v)}{!v.available && <span className="text-destructive"> (missing)</span>}</span>
                    <span className="text-xs text-muted-foreground">{when(v.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </div>
  );
}
