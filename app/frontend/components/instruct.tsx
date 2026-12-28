"use client";

import { Send } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Field } from "@/components/common";
import { ToolState } from "@/components/tools";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, type Project, type Target, type TaskDetail } from "@/lib/api";
import { drafts } from "@/lib/draft";
import { FORMAT_NAME, TASK_TYPES } from "@/lib/format";
import { refresh, useAction } from "@/lib/hooks";

const EXAMPLES: Record<string, string> = {
  production: "Make a three-minute video that explains how volcanoes erupt, for children aged 8 to 12.",
  script_revision: "Shorten the introduction and open with a question. Keep the visual identity.",
  scene_revision: "Change the background of scene 4 to a night sky.",
  visual_revision: "Fix the guide's jacket: it must be yellow in every scene.",
  audio_revision: "Make the narration calmer and more natural.",
  video_revision: "Render the long-form video again with larger subtitles.",
  general: "Research five facts about lava and save them with sources.",
};

/** Every submission becomes one task that can be followed. */
export function Instruct({ project }: { project: Project }) {
  const enabled = project.formats.filter((f) => f.enabled).map((f) => f.kind);
  const hasVideo = project.formats.some((f) => f.latest_video);
  const [type, setType] = useState(hasVideo ? "scene_revision" : "production");
  const [target, setTarget] = useState<Target>(enabled.length === 2 ? "both" : enabled[0]);
  const [text, setText] = useState(() => drafts.get(project.id) ?? ""); // from the chat
  const [scene, setScene] = useState("");
  const [files, setFiles] = useState("");
  const [alone, setAlone] = useState(false);
  const key = useRef<string | null>(null);
  const { busy, run } = useAction();
  const router = useRouter();
  const revision = type.endsWith("_revision");
  const chosen: Target = target === "both" ? (enabled.length === 2 ? "both" : enabled[0]) : enabled.includes(target) ? target : enabled[0];

  return (
    <form
      className="space-y-4"
      onSubmit={async (event) => {
        event.preventDefault();
        key.current ??= crypto.randomUUID(); // a second click or a lost answer cannot create a second task
        const task = await run("send", () => api<TaskDetail>(`/projects/${project.id}/tasks`, {
          body: {
            type, instruction: text, target_format: chosen, scope: alone && type !== "production" && chosen !== "both" ? "format" : "project", scene_ref: revision ? scene : "",
            affected_files: revision ? files.split("\n").map((f) => f.trim()).filter(Boolean) : [], request_key: key.current,
          },
        }), "Task added to the queue");
        key.current = null;
        if (task) {
          drafts.delete(project.id);
          await refresh("/tasks", "/projects");
          router.push(`/task?id=${task.id}`);
        }
      }}
    >
      <Field label="What should Claude do?">
        <Textarea required minLength={3} rows={6} value={text} onChange={(e) => setText(e.target.value)} placeholder={EXAMPLES[type]} className="min-h-32" />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Kind of work">
          <NativeSelect value={type} onChange={(e) => setType(e.target.value)}>
            {Object.entries(TASK_TYPES).map(([value, name]) => <NativeSelectOption key={value} value={value}>{name}</NativeSelectOption>)}
          </NativeSelect>
        </Field>
        <Field label="For">
          <NativeSelect value={chosen} onChange={(e) => setTarget(e.target.value as Target)} disabled={enabled.length < 2}>
            {(enabled.length === 2 ? (["both", ...enabled] as Target[]) : enabled).map((value) => <NativeSelectOption key={value} value={value}>{FORMAT_NAME[value]}</NativeSelectOption>)}
          </NativeSelect>
        </Field>
      </div>
      {revision && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Scene (optional)" hint="Claude finds the affected files itself. This helps it start in the right place.">
            <Input value={scene} onChange={(e) => setScene(e.target.value)} placeholder="scene_004" maxLength={200} />
          </Field>
          <Field label="Files (optional)" hint="One path per line, as shown under Assets.">
            <Textarea rows={2} value={files} onChange={(e) => setFiles(e.target.value)} placeholder="assets/images/scene_004.png" className="font-mono text-xs" />
          </Field>
        </div>
      )}
      {type !== "production" && chosen !== "both" && enabled.length === 2 && (
        <label className="flex items-start gap-2.5">
          <Checkbox checked={alone} onCheckedChange={(value) => setAlone(value === true)} className="mt-0.5" />
          <span>Change only {FORMAT_NAME[chosen].toLowerCase()} files<span className="block text-xs text-muted-foreground">Scripts and shared assets become read-only, so a task for the other format can run at the same time.</span></span>
        </label>
      )}
      {type === "production" && <p className="text-muted-foreground">Claude first writes a plan in steps and makes nothing yet. Then you start the steps one by one, or up to the step you choose.</p>}
      <ToolState />
      <Button type="submit" disabled={!!busy || !text.trim() || !enabled.length}><Send /> {busy ? "Sending…" : "Send to Claude"}</Button>
    </form>
  );
}
