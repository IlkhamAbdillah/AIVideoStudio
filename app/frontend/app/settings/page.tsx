"use client";

import { CheckCircle2, CircleAlert, CircleX, FolderSearch, RefreshCw } from "lucide-react";
import { useState } from "react";
import { cn } from "cn";
import { Confirm, Field, Loading, OpenOutput, PageHeader, Panel, PathLine, Problem, Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, type Check, type Preferences, type Settings } from "@/lib/api";
import { refresh, reportError, useAction, useApi, useConnected } from "@/lib/hooks";

export default function SettingsPage() {
  const { data, error, mutate } = useApi<Settings>("/settings");
  return (
    <>
      <PageHeader title="Settings" />
      <div className="space-y-10">
        <Diagnostics />
        {error ? <Problem error={error} retry={() => mutate()} /> : !data ? <Loading /> : <><OutputFolder key={data.output.path} output={data.output} /><PreferencesForm key={JSON.stringify(data.values)} saved={data.values} /><Storage settings={data} /></>}
      </div>
    </>
  );
}

const ICON = { ok: [CheckCircle2, "text-success", "Working"], warn: [CircleAlert, "text-attention", "Limited"], fail: [CircleX, "text-destructive", "Problem"] } as const;
function Diagnostics() {
  const { data, error } = useApi<{ checks: Check[] }>("/diagnostics");
  const connected = useConnected();
  const { busy, run } = useAction();
  const live: Check = { id: "live", label: "Live updates", status: connected ? "ok" : "fail", detail: connected ? "This page receives changes as they happen." : "The connection to the server was lost.", fix: connected ? "" : "Check the terminal where the app runs." };
  return (
    <Section title="Diagnostics" action={<Button size="sm" variant="outline" disabled={!!busy} onClick={() => run("check", async () => { await api("/diagnostics?refresh=true"); await refresh("/diagnostics", "/setup", "/integrations"); })}><RefreshCw className={cn(busy && "animate-spin")} /> Check again</Button>}>
      {error && <div className="mb-3"><Problem error={error} /></div>}
      {!data ? !error && <Loading /> : (
        <Panel><ul>{[...data.checks, live].map((c) => {
          const [Icon, tone, name] = ICON[c.status];
          return <li key={c.id} className="flex gap-3 border-b px-4 py-2.5 last:border-0"><Icon className={cn("mt-0.5 size-4 shrink-0", tone)} aria-label={name} /><div className="grid min-w-0 flex-1 gap-x-4 sm:grid-cols-[14rem_minmax(0,1fr)]"><span className="font-medium">{c.label}</span><span className="min-w-0 break-words text-muted-foreground">{c.detail}{c.fix && <span className="block text-foreground">{c.fix}</span>}</span></div></li>;
        })}</ul></Panel>
      )}
    </Section>
  );
}

function OutputFolder({ output }: { output: Settings["output"] }) {
  const current = output.windows_path ?? output.path;
  const [path, setPath] = useState(current);
  const { busy, run } = useAction();
  const save = (value: string) => run("save", async () => {
    await api("/settings", { method: "PUT", body: { values: { output_dir: value } } });
    await refresh("/settings", "/diagnostics", "/projects");
  }, "Output folder saved");
  return (
    <Section title="Output folder" action={<OpenOutput label="Open" />}>
      <Panel className="p-5">
        <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); void save(path); }}>
          <Field label="Finished videos are copied here" hint="Each project gets its own folder. A change applies to new videos; copies in the old folder stay there.">
            <Input value={path} onChange={(e) => setPath(e.target.value)} required spellCheck={false} className="font-mono text-xs" />
          </Field>
          {output.problem && <p className="text-attention">{output.problem} The app tries again every minute.</p>}
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" disabled={!!busy} onClick={() => run("pick", async () => { const chosen = await api<{ path: string | null }>("/settings/pick-output-folder", { method: "POST" }); if (chosen.path) setPath(chosen.path); })}><FolderSearch /> {busy === "pick" ? "Waiting for the dialog…" : "Browse…"}</Button>
            <Button type="submit" disabled={!!busy || !path.trim() || path === current}>Save folder</Button>
            {!output.default && <Button variant="ghost" disabled={!!busy} onClick={() => save("")}>Use the default</Button>}
          </div>
        </form>
      </Panel>
    </Section>
  );
}

function PreferencesForm({ saved }: { saved: Preferences }) {
  const [v, setV] = useState(saved);
  const [asking, setAsking] = useState(false);
  const { busy, run } = useAction();
  const set = (change: Partial<Preferences>) => setV({ ...v, ...change });
  const save = (confirm: boolean) => run("save", async () => {
    try {
      await api("/settings", { method: "PUT", body: { values: { ...v, extra_readonly_paths: v.extra_readonly_paths.map((p) => p.trim()).filter(Boolean) }, confirm } });
      await refresh("/settings");
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.code === "confirmation_required") setAsking(true);
      else reportError(error);
    }
  });
  const number = (key: keyof Preferences, label: string, hint?: string, extra: object = {}) => (
    <Field label={label} hint={hint}><Input type="number" min={0} required value={Number.isNaN(v[key]) ? "" : (v[key] as number)} onChange={(e) => set({ [key]: e.target.valueAsNumber })} {...extra} /></Field>
  );
  const toggle = (key: keyof Preferences, label: string, hint: string) => (
    <label className="flex items-start gap-3"><Switch checked={v[key] as boolean} onCheckedChange={(value) => set({ [key]: value })} className="mt-0.5" /><span><span className="font-medium">{label}</span><span className="block text-xs text-muted-foreground">{hint}</span></span></label>
  );
  return (
    <form className="space-y-10" onSubmit={(event) => { event.preventDefault(); void save(false); }}>
      <Section title="Claude">
        <Panel className="grid gap-5 p-5 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Model" hint="Empty uses the default of your account. For example: opus, sonnet."><Input value={v.model} onChange={(e) => set({ model: e.target.value })} placeholder="Default" /></Field>
          <Field label="Effort"><NativeSelect value={v.effort} onChange={(e) => set({ effort: e.target.value })}>{[["", "Default"], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Very high"], ["max", "Maximum"]].map(([value, name]) => <NativeSelectOption key={value} value={value}>{name}</NativeSelectOption>)}</NativeSelect></Field>
          {number("max_budget_usd", "Spending limit per attempt, in US dollars", "Measured at API prices, also with a subscription. 0 means no limit.", { step: "any" })}
          {number("task_timeout_minutes", "Time limit in minutes", "For the work of Claude. Running commands, such as renders, and waiting for your approval do not count.", { min: 1, max: 1440 })}
          {number("command_timeout_minutes", "Longest command, in minutes", "The most that one command, such as a render, may take. Applies to tasks that start from now on.", { min: 10, max: 1440 })}
          {number("idle_timeout_minutes", "Stop after silence, in minutes", "When Claude itself does not answer. Running commands do not count.", { min: 1 })}
          {number("max_concurrent_tasks", "Tasks at the same time", undefined, { min: 1, max: 8 })}
          {number("cpu_percent", "Processor share for tasks, in percent", "All tasks together stay within this part of the CPU, so the computer stays usable. Lower is slower. Applies to tasks that start from now on.", { min: 10, max: 100 })}
          {number("auto_retry_transient", "Automatic retries", "Only when the Claude service was temporarily unavailable.", { max: 5 })}
          <div className="sm:col-span-2 lg:col-span-3">{toggle("resume_interrupted", "Continue interrupted tasks after a restart", "Otherwise they wait until you choose Continue.")}</div>
        </Panel>
      </Section>
      <Section title="Permissions of tasks">
        <Panel className="space-y-5 p-5">
          <p className="max-w-[75ch] text-muted-foreground">A task can only write inside its own project, and cannot read other projects, your home folder or this app’s keys. The system enforces this. The settings below are in addition.</p>
          {toggle("confirm_deletes", "Ask before deleting files", "Also covers emptying files, removing write protection and stopping programs.")}
          {toggle("confirm_installs", "Ask before installing software", "For example npm or pip packages for an animation.")}
          {toggle("confirm_blender", "Ask before running a Blender script", "Blender on Windows is not covered by the isolation: a script can reach all your files. You approve each new script once per task.")}
          {toggle("auto_approve", "Approve automatically, one program at a time", "Answers the questions above for you. The next program starts when the one before has finished, so the computer stays usable.")}
          {toggle("allow_web", "Allow web access", "For research and downloads. When off, web search is removed and download commands are refused.")}
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Folders tasks may read" hint="One full path per line, for example a shared picture library or the folder of another project. Windows paths work too. The tasks and chats of all projects can read these folders, but only a project’s own tasks can write in it."><Textarea rows={3} value={v.extra_readonly_paths.join("\n")} onChange={(e) => set({ extra_readonly_paths: e.target.value ? e.target.value.split("\n") : [] })} className="font-mono text-xs" /></Field>
            {number("approval_timeout_minutes", "Wait for your approval, in minutes", "After that the action is refused.", { min: 1 })}
          </div>
        </Panel>
      </Section>
      <Section title="Files">
        <Panel className="grid gap-5 p-5 sm:grid-cols-2">
          {number("version_copy_limit_mb", "Keep copies of changed files up to, in MB", "Larger files are kept without a copy, as long as they are replaced rather than rewritten. Finished videos are always kept.")}
          {number("reconcile_seconds", "Compare folders with the database every, in seconds", "A safety net. Changes are normally noticed at once.", { min: 5 })}
        </Panel>
      </Section>
      <div className="flex gap-2"><Button type="submit" disabled={!!busy || JSON.stringify(v) === JSON.stringify(saved)}>Save settings</Button><Button variant="ghost" onClick={() => setV(saved)}>Undo changes</Button></div>
      <Confirm open={asking} onClose={() => setAsking(false)} title="Give tasks more freedom?" action="Yes, change it" onConfirm={() => void save(true)}>This opens folders to tasks, or lets them delete files, install software or run Blender scripts without asking you. A Blender script on Windows can reach all your files. Automatic approval applies at once, the rest to every task that starts from now on.</Confirm>
    </form>
  );
}

function Storage({ settings }: { settings: Settings }) {
  const { busy, run } = useAction();
  const names: Record<string, string> = { projects: "Projects", global_rules: "Global rules", global_library: "Global library", task_data: "Task data and logs", database: "Database", backups: "Backups", config: "Configuration" };
  return (
    <Section title="Storage">
      <Panel className="space-y-4 p-5">
        <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[12rem_minmax(0,1fr)]">{Object.entries(settings.folders).map(([key, location]) => <div key={key} className="contents"><dt className="py-1 text-muted-foreground">{names[key]}</dt><dd className="min-w-0"><PathLine location={location} /></dd></div>)}</dl>
        <div className="flex flex-wrap gap-2 border-t pt-4">
          <Button variant="outline" disabled={!!busy} onClick={() => run("backup", async () => { await api("/backups", { method: "POST" }); await refresh("/diagnostics"); }, "Database backed up")}>Back up the database</Button>
          <Button variant="outline" disabled={!!busy} onClick={() => run("sync", async () => { await api("/reconcile", { method: "POST" }); await refresh("/"); }, "Folders and database compared")}>Compare folders now</Button>
          {settings.server.login_required && <Button variant="ghost" disabled={!!busy} onClick={() => run("logout", async () => { await api("/auth/logout", { method: "POST" }); await refresh("/auth"); })}>Sign out of this browser</Button>}
        </div>
      </Panel>
    </Section>
  );
}
