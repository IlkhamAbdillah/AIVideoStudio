"use client";

import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { cn } from "cn";
import { Field, Loading, PageHeader, Panel, Problem, Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { api, type Integration } from "@/lib/api";
import { refresh, useAction, useApi } from "@/lib/hooks";

const STATE = { ready: ["Ready", "text-success"], limited: ["Limited", "text-attention"], unavailable: ["Not available", "text-muted-foreground"] } as const;

export default function Integrations() {
  const { data, error, mutate } = useApi<{ integrations: Integration[] }>("/integrations");
  const { busy, run } = useAction();
  const services = data?.integrations.filter((i) => i.configurable.length) ?? [];
  const tools = data?.integrations.filter((i) => !i.configurable.length) ?? [];
  return (
    <>
      <PageHeader title="Integrations" note="Claude is told only about tools that answer when a task starts. Everything here except FFmpeg is optional.">
        <Button variant="outline" disabled={!!busy} onClick={() => run("check", async () => { await api("/integrations/health"); await refresh("/integrations", "/diagnostics"); })}><RefreshCw className={cn(busy && "animate-spin")} /> Check again</Button>
      </PageHeader>
      {error ? <Problem error={error} retry={() => mutate()} /> : !data ? <Loading rows={5} /> : (
        <div className="space-y-8">
          <Section title="Services"><div className="grid gap-4 lg:grid-cols-2">{services.map((i) => <Service key={i.name} i={i} />)}</div></Section>
          <Section title="Programs on this computer">
            <Panel><ul>{tools.map((i) => (
              <li key={i.name} className="grid gap-x-4 gap-y-0.5 border-b px-4 py-3 last:border-0 sm:grid-cols-[14rem_minmax(0,1fr)_auto]">
                <div><p className="font-medium">{i.title}</p><p className="text-xs text-muted-foreground">{i.about}</p></div>
                <p className="text-muted-foreground">{i.detail} {i.fix && <span className="font-mono text-xs">{i.fix}</span>}</p>
                <span className={cn("text-xs font-medium", STATE[i.status][1])}>{STATE[i.status][0]}</span>
              </li>
            ))}</ul></Panel>
          </Section>
        </div>
      )}
    </>
  );
}

function Service({ i }: { i: Integration }) {
  const [url, setUrl] = useState(i.config.url ?? "");
  const [transport, setTransport] = useState(i.config.transport ?? "auto");
  const { busy, run } = useAction();
  return (
    <Panel className="space-y-4 p-5">
      <div className="flex items-start justify-between gap-3"><div><h3 className="font-medium">{i.title}</h3><p className="text-muted-foreground">{i.about}</p></div><span className={cn("text-xs font-medium", STATE[i.status][1])}>{STATE[i.status][0]}</span></div>
      <p>{i.detail} <span className="text-muted-foreground">{i.fix}</span></p>
      <form className="space-y-3 border-t pt-4" onSubmit={(event) => { event.preventDefault(); void run("save", async () => { await api(`/integrations/${i.name}`, { method: "PUT", body: { url, ...(i.configurable.includes("transport") && { transport }) } }); await refresh("/integrations", "/diagnostics"); }, "Saved"); }}>
        <Field label="Address"><Input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder={i.default_url ?? ""} /></Field>
        {i.configurable.includes("transport") && (
          <Field label="Connection"><NativeSelect value={transport} onChange={(e) => setTransport(e.target.value)}><NativeSelectOption value="auto">Running service, otherwise its command</NativeSelectOption><NativeSelectOption value="api">Running service only</NativeSelectOption><NativeSelectOption value="cli">Command only</NativeSelectOption></NativeSelect></Field>
        )}
        <Button type="submit" size="sm" variant="outline" disabled={!!busy}>Save and check</Button>
      </form>
    </Panel>
  );
}
