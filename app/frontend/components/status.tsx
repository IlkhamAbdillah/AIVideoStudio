import { cn } from "cn";

type Tone = "live" | "attention" | "success" | "destructive" | "idle";
const STATES: Record<string, [string, Tone]> = {
  queued: ["Queued", "idle"],
  preparing: ["Preparing context", "live"],
  running: ["Running", "live"],
  waiting_tool: ["Waiting for tool", "live"],
  waiting_approval: ["Waiting for your approval", "attention"],
  producing: ["Producing assets", "live"],
  rendering: ["Rendering", "live"],
  validating: ["Validating", "live"],
  completed: ["Completed", "success"],
  planned: ["Plan ready", "attention"],
  needs_input: ["Needs your decision", "attention"],
  failed: ["Failed", "destructive"],
  cancelled: ["Cancelled", "idle"],
  not_started: ["Not started", "idle"],
  in_production: ["In production", "live"],
  in_progress: ["In progress", "idle"],
  ready: ["Video ready", "success"],
};
const TEXT: Record<Tone, string> = {
  live: "text-live", attention: "text-attention", success: "text-success", destructive: "text-destructive", idle: "text-muted-foreground",
};

export const statusName = (status: string) => STATES[status]?.[0] ?? status;

export function Status({ status, className }: { status: string; className?: string }) {
  const [name, tone] = STATES[status] ?? [status, "idle"];
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap", TEXT[tone], className)}>
      <span className={cn("size-1.5 rounded-full bg-current", (tone === "live" || tone === "attention") && "live-dot")} aria-hidden />
      {name}
    </span>
  );
}
