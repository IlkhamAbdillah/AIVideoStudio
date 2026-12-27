export function clock(seconds: number) {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

export function bytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${Math.round(n / 1024)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function when(iso: string) {
  const date = new Date(iso);
  const minutes = Math.round((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)} h ago`;
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export const exact = (iso: string) => new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "medium" });
export const time = (iso: string) => new Date(iso).toLocaleTimeString("en-GB");
export const seconds = (from: string, to?: string | null) => (new Date(to ?? Date.now()).getTime() - new Date(from).getTime()) / 1000;

export const FORMAT_NAME = { long: "Long-form", short: "Short-form", both: "Both formats" } as const;
export const TASK_TYPES: Record<string, string> = {
  production: "New production",
  script_revision: "Script revision",
  scene_revision: "Scene revision",
  visual_revision: "Visual revision",
  audio_revision: "Audio revision",
  video_revision: "Full video revision",
  general: "General instruction",
};
export const taskKind = (t: { type: string; revision: number | null; planning: boolean; plan_step: number | null }) =>
  t.planning ? "Plan for a new production" : t.plan_step ? `Production, step ${t.plan_step}` : `${TASK_TYPES[t.type]}${t.revision ? ` ${t.revision}` : ""}`;
