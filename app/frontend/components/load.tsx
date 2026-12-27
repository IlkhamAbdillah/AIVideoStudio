"use client";

import { useState } from "react";
import { Panel, Section } from "@/components/common";
import type { Load } from "@/lib/api";
import { bytes, time } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Point = { at: number; percent: number; text: string };

/** Processor, graphics and memory of this computer, as in Task Manager. The server measures only while a task runs or this is open. */
export function ComputerLoad() {
  const { data, error } = useApi<Load>("/load", { every: 2000 });
  if (error) return null;
  const samples = data?.samples ?? [];
  const cpu = samples.map((s) => ({ at: s.at, percent: s.cpu, text: `${Math.round(s.cpu)}%` }));
  const gpu = samples.flatMap((s) => (s.gpu == null ? [] : [{ at: s.at, percent: s.gpu, text: `${s.gpu}%` }]));
  const memory = samples.map((s) => ({ at: s.at, percent: (100 * s.memory) / data!.memory_total, text: `${bytes(s.memory)} (${Math.round((100 * s.memory) / data!.memory_total)}%)` }));
  return (
    <Section title="This computer" action={data?.partial && <span className="text-xs text-muted-foreground">Only the Linux part (WSL). Windows did not answer.</span>}>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-[repeat(auto-fit,minmax(18rem,1fr))]">
        <Graph name="CPU" points={cpu} load={data} />
        {gpu.length > 0 && <Graph name="GPU" points={gpu} load={data} />}
        <Graph name="RAM" points={memory} load={data} note={data?.memory_total ? `of ${bytes(data.memory_total)}` : undefined} />
      </div>
    </Section>
  );
}

function Graph({ name, points, load, note }: { name: string; points: Point[]; load?: Load; note?: string }) {
  const [hover, setHover] = useState<number | null>(null); // 0 to 1, from left to right
  const last = points.at(-1);
  const span = load?.window ?? 300;
  const start = (load?.now ?? 0) - span;
  const x = (p: Point) => Math.min(1, Math.max(0, (p.at - start) / span));
  const near = hover === null || !points.length ? null : points.reduce((a, b) => (Math.abs(x(b) - hover) < Math.abs(x(a) - hover) ? b : a));
  // Nothing was measured during a pause, so the line is not drawn across it.
  const runs: Point[][] = [];
  points.forEach((p, i) => (i && p.at - points[i - 1].at < 15 ? runs.at(-1)!.push(p) : runs.push([p])));
  const line = (run: Point[]) => run.map((p) => `${(x(p) * 100).toFixed(2)},${(100 - p.percent).toFixed(2)}`).join(" L");
  const peak = points.reduce<Point | null>((a, b) => (a && a.percent >= b.percent ? a : b), null);
  return (
    <Panel className="min-w-0 p-4">
      <div className="mb-3 flex items-baseline gap-2">
        <h3 className="text-muted-foreground">{name}</h3>
        <span className="text-lg font-semibold tabular-nums">{last?.text ?? "Measuring…"}</span>
        {last && note && <span className="text-xs text-muted-foreground">{note}</span>}
      </div>
      <div
        role="img" aria-label={last && peak ? `${name} in the last ${span / 60} minutes: now ${last.text}, highest ${peak.text}` : `${name}: no measurement yet`}
        className="relative h-28 border-y"
        onPointerMove={(e) => { const box = e.currentTarget.getBoundingClientRect(); setHover((e.clientX - box.left) / box.width); }} onPointerLeave={() => setHover(null)}
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" aria-hidden>
          <line x1="0" x2="100" y1="50" y2="50" className="stroke-border" vectorEffect="non-scaling-stroke" />
          {runs.map((run) => (
            <g key={run[0].at}>
              <path d={`M${(x(run[0]) * 100).toFixed(2)},100 L${line(run)} L${(x(run.at(-1)!) * 100).toFixed(2)},100 Z`} className="fill-foreground/8" />
              <path d={`M${line(run)}`} className="fill-none stroke-foreground/80" strokeWidth="2" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
            </g>
          ))}
        </svg>
        {near && (
          <>
            <div className="pointer-events-none absolute inset-y-0 w-px bg-muted-foreground/60" style={{ left: `${x(near) * 100}%` }} />
            <div className="pointer-events-none absolute size-2 -translate-1/2 rounded-full bg-foreground ring-2 ring-card" style={{ left: `${x(near) * 100}%`, top: `${100 - near.percent}%` }} />
            <div className="pointer-events-none absolute top-1 z-10 rounded-md border bg-popover px-2 py-1 text-xs whitespace-nowrap tabular-nums" style={x(near) > 0.5 ? { right: `calc(${100 - x(near) * 100}% + 8px)` } : { left: `calc(${x(near) * 100}% + 8px)` }}>
              <span className="font-medium">{near.text}</span> <span className="text-muted-foreground">{time(new Date(near.at * 1000).toISOString())}</span>
            </div>
          </>
        )}
      </div>
      <div className="mt-1.5 flex justify-between text-xs text-muted-foreground"><span>{span / 60} min ago</span><span>Scale 0 to 100%</span><span>Now</span></div>
    </Panel>
  );
}
