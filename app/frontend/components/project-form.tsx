"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { cn } from "cn";
import { Field } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, type FormatKind, type FormatSettings, type Project } from "@/lib/api";
import { FORMAT_NAME } from "@/lib/format";
import { refresh, useAction } from "@/lib/hooks";

export type ProjectValues = { name: string; description: string; instructions: string; formats: FormatSettings[] };
const SIZES: Record<FormatKind, [number, number][]> = {
  long: [[1280, 720], [1920, 1080], [2560, 1440], [3840, 2160]],
  short: [[720, 1280], [1080, 1920], [1440, 2560], [2160, 3840]],
};
const DEFAULTS: FormatSettings[] = [
  { kind: "long", enabled: true, width: 1920, height: 1080, fps: 30, target_seconds: null },
  { kind: "short", enabled: false, width: 1080, height: 1920, fps: 30, target_seconds: null },
];

/** The form for a new project, empty or with the text of an idea. */
export function NewProject({ open, onOpenChange, idea }: { open: boolean; onOpenChange: (open: boolean) => void; idea?: { name: string; description: string } }) {
  const router = useRouter();
  const { busy, run } = useAction();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader><DialogTitle>New project</DialogTitle></DialogHeader>
        <ProjectForm
          action="Create project" busy={!!busy} initial={idea && { ...idea, instructions: "", formats: DEFAULTS }}
          onSubmit={async (values) => {
            const project = await run("create", () => api<Project>("/projects", { body: { ...values, formats: values.formats.filter((f) => f.enabled) } }));
            if (project) { await refresh("/projects", "/overview"); router.push(`/project?id=${project.id}&tab=instructions`); }
          }}
        />
      </DialogContent>
    </Dialog>
  );
}

export function ProjectForm({ initial, action, busy, onSubmit }: { initial?: ProjectValues; action: string; busy: boolean; onSubmit: (values: ProjectValues) => void }) {
  const [values, setValues] = useState<ProjectValues>(() => ({
    name: initial?.name ?? "", description: initial?.description ?? "", instructions: initial?.instructions ?? "",
    formats: DEFAULTS.map((d) => initial ? { ...d, enabled: false, ...initial.formats.find((f) => f.kind === d.kind) } : d),
  }));
  const set = (change: Partial<ProjectValues>) => setValues({ ...values, ...change });
  const setFormat = (kind: FormatKind, change: Partial<FormatSettings>) => set({ formats: values.formats.map((f) => (f.kind === kind ? { ...f, ...change } : f)) });
  const none = !values.formats.some((f) => f.enabled);
  return (
    <form
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({ ...values, formats: values.formats.map(({ kind, enabled, width, height, fps, target_seconds }) => ({ kind, enabled, width, height, fps, target_seconds })) });
      }}
    >
      <Field label="Name"><Input required maxLength={200} value={values.name} onChange={(e) => set({ name: e.target.value })} placeholder="How volcanoes erupt" /></Field>
      <Field label="Description" hint="What the video is about and who it is for."><Textarea rows={2} maxLength={5000} value={values.description} onChange={(e) => set({ description: e.target.value })} /></Field>
      <fieldset className="space-y-3">
        <legend className="mb-2 font-medium">Formats</legend>
        {values.formats.map((f) => {
          const name = FORMAT_NAME[f.kind];
          const known = SIZES[f.kind].some(([w, h]) => w === f.width && h === f.height);
          return (
            <div key={f.kind} className={cn("rounded-lg border p-3", !f.enabled && "text-muted-foreground")}>
              <label className="flex items-center gap-3">
                <Checkbox checked={f.enabled} onCheckedChange={(value) => setFormat(f.kind, { enabled: value === true })} />
                <span className={cn("rounded-[3px] border-2 border-current", f.kind === "long" ? "h-[18px] w-8" : "h-8 w-[18px]")} aria-hidden />
                <span className="font-medium">{name}</span>
                <span className="text-xs text-muted-foreground">{f.kind === "long" ? "Landscape, 16:9 by default" : "Portrait, 9:16 by default"}</span>
              </label>
              {f.enabled && (
                <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
                  <Field label="Resolution">
                    <NativeSelect aria-label={`${name} resolution`} value={known ? `${f.width}x${f.height}` : "custom"} onChange={(e) => { const [w, h] = e.target.value.split("x").map(Number); setFormat(f.kind, h ? { width: w, height: h } : { width: f.width + 2 }); }}>
                      {SIZES[f.kind].map(([w, h]) => <NativeSelectOption key={w} value={`${w}x${h}`}>{w} × {h}</NativeSelectOption>)}
                      <NativeSelectOption value="custom">Other…</NativeSelectOption>
                    </NativeSelect>
                  </Field>
                  <Field label="Frame rate">
                    <NativeSelect aria-label={`${name} frame rate`} value={f.fps} onChange={(e) => setFormat(f.kind, { fps: Number(e.target.value) })}>
                      {[...new Set([24, 25, 30, 50, 60, f.fps])].sort((a, b) => a - b).map((n) => <NativeSelectOption key={n} value={n}>{n} fps</NativeSelectOption>)}
                    </NativeSelect>
                  </Field>
                  <Field label="Length in seconds"><Input type="number" min={1} max={36000} aria-label={`${name} length in seconds`} placeholder="Any" value={f.target_seconds ?? ""} onChange={(e) => setFormat(f.kind, { target_seconds: e.target.value ? Number(e.target.value) : null })} /></Field>
                  {!known && (
                    <>
                      <Field label="Width"><Input type="number" min={128} max={7680} step={2} value={f.width} onChange={(e) => setFormat(f.kind, { width: Number(e.target.value) })} /></Field>
                      <Field label="Height"><Input type="number" min={128} max={7680} step={2} value={f.height} onChange={(e) => setFormat(f.kind, { height: Number(e.target.value) })} /></Field>
                    </>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {none && <p className="text-xs text-destructive">Choose at least one format.</p>}
      </fieldset>
      <Field label="Standing instructions" hint="Given to Claude with every task of this project."><Textarea rows={3} maxLength={20000} value={values.instructions} onChange={(e) => set({ instructions: e.target.value })} /></Field>
      <Button type="submit" disabled={busy || none || !values.name.trim()}>{action}</Button>
    </form>
  );
}
