"use client";

import Link from "next/link";
import type { Integration } from "@/lib/api";
import { useApi } from "@/lib/hooks";

/** Which tools a task could use if it was sent now. */
export function ToolState() {
  const { data, error } = useApi<{ integrations: Integration[] }>("/integrations", { every: 60_000 });
  const names = (state: Integration["status"]) => data?.integrations.filter((i) => i.status === state) ?? [];
  const limited = names("limited"), missing = names("unavailable");
  const service = data?.integrations.find((i) => i.name === "voice_studio");
  return (
    <div role="group" aria-label="Tools for this task" className="space-y-1 rounded-lg border px-4 py-3 text-xs text-muted-foreground">
      {!data ? <p>{error ? "The tools could not be checked." : "Checking the tools…"}</p> : (
        <>
          <p><span className="text-success">Ready:</span> {names("ready").map((i) => i.title).join(", ") || "none"}</p>
          {limited.map((i) => <p key={i.name}><span className="text-attention">Limited:</span> {i.title}. {i.detail} {i.fix}</p>)}
          {missing.length > 0 && <p>Not available: {missing.map((i) => i.title).join(", ")}</p>}
          {service && service.status !== "limited" && <p>{service.title}: {service.detail} {service.fix}</p>}
        </>
      )}
      <Link href="/integrations" className="underline underline-offset-3 hover:text-foreground">Integrations</Link>
    </div>
  );
}
