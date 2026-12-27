import type { ChatMessage, UsageLimits } from "@/lib/api";
import { when } from "@/lib/format";

/** Reported by Claude Code during the last task or chat, so it is only shown when it exists. */
export function Limits({ limits }: { limits: UsageLimits | null | undefined }) {
  const windows = Object.entries(limits?.unifiedWindows ?? {});
  if (!limits || !windows.length) return null;
  const names: Record<string, string> = { five_hour: "5-hour limit", seven_day: "weekly limit" };
  return <p className="text-xs text-muted-foreground tabular-nums">Claude usage {when(limits.at)}: {windows.map(([k, w]) => `${Math.round(w.utilization * 100)}% of ${names[k] ?? k}`).join(", ")}</p>;
}

const number = (n: number) => n.toLocaleString("en");

/** Tokens and cost of the given answers, as Claude Code reported them. An answer without a report is not guessed. */
function describe(messages: ChatMessage[]) {
  const known = messages.filter((m) => m.usage);
  if (!known.length) return null;
  const sum = (key: string) => known.reduce((total, m) => total + (m.usage?.[key] ?? 0), 0);
  const cached = sum("cache_read_input_tokens");
  const read = sum("input_tokens") + sum("cache_creation_input_tokens") + cached;
  const cost = known.reduce((total, m) => total + (m.cost_usd ?? 0), 0);
  return `${number(read)} tokens read${cached ? ` (${number(cached)} from cache)` : ""}, ${number(sum("output_tokens"))} written${known.some((m) => m.cost_usd !== null) ? `, $${cost.toFixed(3)} at API prices` : ""}`;
}

export function AnswerTokens({ message }: { message: ChatMessage }) {
  const text = describe([message]);
  return text && <p className="text-xs text-muted-foreground tabular-nums">{text}</p>;
}

export function ChatTokens({ messages }: { messages: ChatMessage[] }) {
  const text = describe(messages);
  const unknown = messages.filter((m) => m.role === "assistant" && m.status !== "running" && !m.usage).length;
  return text && <p className="text-xs text-muted-foreground tabular-nums">This chat: {text}{unknown > 0 && `. Not counted: ${unknown} ${unknown === 1 ? "answer" : "answers"} without a report`}</p>;
}
