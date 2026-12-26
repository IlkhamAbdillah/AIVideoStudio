"use client";

import { useState } from "react";
import { cn } from "cn";
import { Notice, Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, type Rule } from "@/lib/api";
import { when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const STATUS: Record<string, [string, string]> = {
  ready: ["In use", "text-success"], template: ["Template", "text-muted-foreground"], empty: ["Empty", "text-muted-foreground"], too_large: ["Too large", "text-destructive"],
};
const SOURCE: Record<string, string> = { template: "starting text", app: "saved here", disk: "changed outside the app" };

/** A list of rule files beside the editor of the chosen one. `base` is the API address they belong to. */
export function RuleFiles({ rules, base, readOnly }: { rules: Rule[]; base: string; readOnly?: boolean }) {
  const [name, setName] = useState(rules[0]?.name);
  const rule = rules.find((r) => r.name === name) ?? rules[0];
  if (!rule) return null;
  return (
    <Panel className="grid md:grid-cols-[17rem_minmax(0,1fr)]">
      <ul className="border-b p-2 md:border-r md:border-b-0">
        {rules.map((r) => (
          <li key={r.name}>
            <button type="button" onClick={() => setName(r.name)} aria-pressed={r.name === rule.name} className={cn("flex w-full items-baseline justify-between gap-2 rounded-md px-3 py-2 text-left hover:bg-accent", r.name === rule.name && "bg-accent")}>
              <span>{r.title}</span><span className={cn("text-xs whitespace-nowrap", STATUS[r.status]?.[1])}>{STATUS[r.status]?.[0]}</span>
            </button>
          </li>
        ))}
      </ul>
      <RuleEditor key={rule.name} rule={rule} base={base} readOnly={readOnly} />
    </Panel>
  );
}

function RuleEditor({ rule, base, readOnly }: { rule: Rule; base: string; readOnly?: boolean }) {
  // The draft remembers the version it started from, so a change made elsewhere is noticed instead of overwritten.
  const [draft, setDraft] = useState<{ text: string; from: number } | null>(null);
  const [note, setNote] = useState("");
  const [version, setVersion] = useState(0);
  const { busy, run } = useAction();
  const old = useApi<string>(version && version !== rule.version ? `${base}/${rule.name}/versions/${version}` : null);
  const history = version !== 0 && version !== rule.version;
  const outdated = draft && draft.from !== rule.version;
  return (
    <div className="min-w-0 space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-56"><h3 className="font-medium">{rule.title}</h3><p className="text-muted-foreground">{rule.purpose} {rule.status_detail}</p></div>
        <div className="w-60">
          <NativeSelect size="sm" aria-label="Version" value={history ? version : rule.version} onChange={(e) => setVersion(Number(e.target.value))}>
            {rule.versions.map((v) => <NativeSelectOption key={v.number} value={v.number}>Version {v.number}, {SOURCE[v.source]}, {when(v.created_at)}{v.note && `: ${v.note}`}</NativeSelectOption>)}
          </NativeSelect>
        </div>
      </div>
      {outdated && <Notice tone="attention" title={`This file is now at version ${rule.version}.`} action={<Button size="sm" variant="outline" onClick={() => setDraft(null)}>Load version {rule.version}</Button>}>Copy your text before you load the new version.</Notice>}
      <Textarea
        aria-label={`Text of ${rule.name}`} spellCheck={false} readOnly={readOnly || history} value={history ? (old.data ?? "") : (draft?.text ?? rule.content)}
        onChange={(e) => setDraft({ text: e.target.value, from: draft?.from ?? rule.version })}
        className={cn("field-sizing-fixed h-96 font-mono text-xs leading-relaxed", (readOnly || history) && "text-muted-foreground")}
      />
      {history ? (
        <div className="flex gap-2">
          {!readOnly && <Button size="sm" variant="outline" disabled={old.data === undefined} onClick={() => { setDraft({ text: old.data ?? "", from: rule.version }); setNote(`Text of version ${version}`); setVersion(0); }}>Use this text again</Button>}
          <Button size="sm" variant="ghost" onClick={() => setVersion(0)}>Back to the current version</Button>
        </div>
      ) : !readOnly && (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void run("save", async () => {
              await api(base, { method: "PUT", body: { name: rule.name, content: draft?.text ?? rule.content, base_version: draft?.from ?? rule.version, note } });
              await refresh("/rules", "/projects");
              setDraft(null);
              setNote("");
            }, "Saved as a new version");
          }}
        >
          <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What changed (optional)" aria-label="What changed" maxLength={300} className="max-w-xs" />
          <Button type="submit" disabled={!draft || draft.text === rule.content || !!busy}>Save</Button>
          {draft && <Button variant="ghost" onClick={() => setDraft(null)}>Discard changes</Button>}
          <span className="ml-auto font-mono text-xs text-muted-foreground">{rule.path}</span>
        </form>
      )}
    </div>
  );
}
