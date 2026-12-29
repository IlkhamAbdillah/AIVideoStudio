"use client";

import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { cn } from "cn";
import { Confirm, Field, Loading, PageHeader, Panel, Problem, Section } from "@/components/common";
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
          <Section title="Services"><div className="grid gap-4 lg:grid-cols-2">{services.map((i) => i.configurable.includes("model") ? <KeyService key={i.name} i={i} /> : <Service key={i.name} i={i} />)}</div></Section>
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

const MODELS = [["s3-pro", "S3 Pro, recommended"], ["s3-pro-free", "S3 Pro, free with fair-use limits"], ["drama-3", "Drama 3, expressive and more expensive"], ["s2.1-pro", "S2.1 Pro, previous generation"]] as const;

function KeyService({ i }: { i: Integration }) {
  const [key, setKey] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const connected = i.config.connector === "on";
  const { busy, run } = useAction();
  const change = (name: string, path: string, method: string, body: object | undefined, done: string) => run(name, async () => { await api(`/integrations/${i.name}${path}`, { method, body }); await refresh("/integrations"); return true; }, done);
  return (
    <Panel className="space-y-4 p-5">
      <div className="flex items-start justify-between gap-3"><div><h3 className="font-medium">{i.title}</h3><p className="text-muted-foreground">{i.about}</p></div><span className={cn("text-xs font-medium", STATE[i.status][1])}>{STATE[i.status][0]}</span></div>
      <p className="break-words">{i.detail} <span className="text-muted-foreground">{i.fix}</span></p>
      <div className="space-y-2 border-t pt-4">
        <p className="font-medium">Connection of your Claude account</p>
        <p className="text-xs text-muted-foreground">If Fish Audio is a connector in Claude, tasks can use it without an API key. Speech uses the credits of your Fish Audio plan first.</p>
        <div className="flex flex-wrap gap-2">
          {connected ? <Button size="sm" variant="outline" disabled={!!busy} onClick={() => void change("connector", "", "PUT", { connector: "" }, "Connection turned off")}>Turn off</Button>
            : <Button size="sm" disabled={!!busy} onClick={() => setConnecting(true)}>{busy === "connector" ? "Asking Claude Code…" : "Use the connection"}</Button>}
          <Button size="sm" variant="ghost" render={<a href="https://claude.ai/customize/connectors" target="_blank" rel="noreferrer" />} nativeButton={false}>Connectors in Claude</Button>
        </div>
      </div>
      <form className="space-y-3 border-t pt-4" onSubmit={async (event) => { event.preventDefault(); if (await change("key", "/key", "PUT", { key }, "Key saved")) setKey(""); }}>
        <Field label={i.key_saved ? "Replace the API key" : "API key"} hint="The other way, for people without the connector. Stored on this computer only and never shown again. Claude can use the voices but cannot see the key."><Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder={i.key_saved ? "A key is saved" : "Paste the key here"} /></Field>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" size="sm" disabled={!!busy || !key.trim()}>Check and save key</Button>
          {i.key_saved && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => setDeleting(true)}>Delete key</Button>}
          <Button size="sm" variant="ghost" render={<a href="https://fish.audio/app/api-keys/" target="_blank" rel="noreferrer" />} nativeButton={false}>Get a key</Button>
        </div>
      </form>
      <Field label="Model" hint="With an API key, paid models use your API credit. The free model needs a key."><NativeSelect value={i.config.model || "s3-pro"} disabled={!!busy} onChange={(e) => void change("model", "", "PUT", { model: e.target.value }, "Saved")}>{MODELS.map(([value, label]) => <NativeSelectOption key={value} value={value}>{label}</NativeSelectOption>)}</NativeSelect></Field>
      <Confirm open={connecting} onClose={() => setConnecting(false)} title={`Let tasks use your ${i.title} connection?`} action="Use the connection" onConfirm={() => void change("connector", "", "PUT", { connector: "on", confirm: true }, "Connection turned on")}>
        Tasks can then search voices, make speech, and see your recent speech and your credits. Speech spends credits, and Claude does not ask before each one. Tasks get no other tool of {i.title} and no other connector.
      </Confirm>
      <Confirm open={deleting} onClose={() => setDeleting(false)} title={`Delete the key of ${i.title}?`} action="Delete key" destructive onConfirm={() => void change("delete", "/key", "DELETE", undefined, "Key deleted")}>
        Claude can then no longer use its voices. The key itself stays valid at {i.title} until you delete it there.
      </Confirm>
    </Panel>
  );
}
