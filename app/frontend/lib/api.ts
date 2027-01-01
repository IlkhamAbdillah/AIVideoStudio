export type FormatKind = "long" | "short";
export type Target = FormatKind | "both";
export type Location = { path: string; windows_path: string | null };
export type Media = {
  duration?: number; width?: number; height?: number; aspect?: string; fps?: number | null;
  video_codec?: string; audio_codec?: string; bitrate?: number; sample_rate?: number; channels?: number;
};
export type Video = {
  id: number; project_id: number; project_name: string; asset_id: number; task_id: number | null; format: FormatKind; kind: "final" | "render";
  version: number; latest: boolean; path: string; size: number; media: Media; available: boolean; location: Location; exported: Location | null;
  playback_problem: string | null; created_at: string;
};
export type FormatSettings = { kind: FormatKind; enabled: boolean; width: number; height: number; fps: number; target_seconds: number | null };
export type ProjectFormat = FormatSettings & { aspect: string; status: string; status_task_id: number | null; latest_video: Video | null };
export type Task = {
  id: number; project_id: number; project_name: string; type: string; instruction: string; target_format: Target; scope: "project" | "format";
  scene_ref: string; status: string; status_detail: string; outcome: string | null; summary: string | null; error_code: string | null;
  error_message: string | null; error_hint: string | null; recoverable: boolean; attempts: number; parent_task_id: number | null; revision: number | null;
  created_at: string; started_at: string | null; finished_at: string | null; active: boolean; can_resume: boolean;
  planning: boolean; plan_task_id: number | null; plan_step: number | null;
};
export type PlanStep = {
  number: number; title: string; work: string; result: string; load: "light" | "cpu" | "gpu" | "cpu_and_gpu"; load_note: string;
  task_id: number | null; status: string | null;
};
export type Plan = { task_id: number; until: number | null; next: number | null; replaced_by: number | null; closed: boolean; steps: PlanStep[] };
export type Execution = {
  id: number; attempt: number; mode: string; pid: number | null; session_id: string | null; cli_version: string | null; model: string | null;
  command: string[] | null; log_file: string | null; status: string; exit_code: number | null; stderr: string | null;
  usage: Record<string, number> | null; cost_usd: number | null; turns: number | null; started_at: string; ended_at: string | null;
};
export type RuleConflict = { rule_file: string; rule: string; conflict: string; proposed_change: string; edits?: { find: string; replace: string }[] };
export type TaskResult = {
  outcome: string; summary: string; scope?: string; deliverables?: string[]; rules_checked?: string[]; rule_conflicts: RuleConflict[]; questions?: string[];
  consistency?: { checked: boolean; notes: string; issues: string[] };
};
export type Answer = { message: string; at: string; attempt: number; asked: { outcome: string | null; summary: string | null; questions: string[] | null; rule_conflicts: RuleConflict[] | null } };
export type FileChange = { path: string; change: "created" | "modified" | "deleted"; size: number | null; asset_id?: number | null };
export type VideoRef = { id: number; format: FormatKind; version: number };
export type Revision = {
  id: number; number: number; task_id: number; kind: string; target_format: Target; summary: string; affected_files: string[]; base_videos: VideoRef[];
  new_videos: VideoRef[]; changed_files: FileChange[]; created_at: string; finished_at: string | null; status: string; instruction: string;
  answers?: { message: string; at: string }[];
};
export type Approval = {
  id: number; task_id: number; project_id: number; project_name: string; tool: string; reason: string; detail: string; status: string;
  created_at: string; decided_at: string | null;
};
export type TaskDetail = Task & {
  task_ids?: number[]; // with the later tasks that older projects made for answers
  result: TaskResult | null; checks: { name: string; ok: boolean; detail: string }[] | null; rule_versions: Record<string, number> | null;
  outputs: FileChange[]; videos: Video[]; executions: Execution[]; approvals: Approval[]; answers?: Answer[]; follow_ups: number[]; revision_detail: Revision | null; plan: Plan | null;
};
export type LogEntry = { n: number; at: string; kind: string; text: string; tool?: string; detail?: string; truncated?: number };
export type Asset = {
  id: number; project_id: number; project_name?: string; path: string; folder: string; name: string; kind: string; mime: string; size: number;
  media: Media | null; version: number; task_id: number | null; created_at: string; updated_at: string; missing: boolean; text: boolean; thumbnail: boolean;
};
export type AssetDetail = Asset & {
  location: Location; versions: { number: number; size: number; task_id: number | null; created_at: string; current: boolean; available: boolean }[];
};
export type Project = {
  id: number; name: string; description: string; instructions: string; archived: boolean; created_at: string; last_activity: string; status: string;
  formats: ProjectFormat[]; active_tasks: Task[]; queued: number; last_task: Task | null; file_counts: Record<string, number>; folder: Location; output: Location; stored: boolean; thumbnail: Asset | null;
  recent_files?: Asset[]; plan?: Plan | null;
};
export type Rule = {
  name: string; path: string; title: string; purpose: string; level: number; level_name: string; content: string; version: number; updated_at: string;
  status: string; status_detail: string; versions: { number: number; source: string; note: string; created_at: string }[];
};
export type Check = { id: string; label: string; status: "ok" | "warn" | "fail"; detail: string; fix: string };
export type Integration = {
  name: string; title: string; kind: string; about: string; configurable: string[]; config: Record<string, string>; default_url: string | null;
  key_saved?: boolean | null; // null when the tool needs no key
  status: "ready" | "limited" | "unavailable"; detail: string; fix: string; facts: Record<string, unknown>;
};
export type Activity = {
  id: number; at: string; level: string; category: string; message: string; project_id: number | null; project_name: string | null; task_id: number | null;
};
export type UsageLimits = { at: string; status?: string; unifiedWindows?: Record<string, { utilization: number; resetsAt: number }> };
export type Preferences = {
  max_concurrent_tasks: number; cpu_percent: number; task_timeout_minutes: number; command_timeout_minutes: number; idle_timeout_minutes: number; approval_timeout_minutes: number; auto_retry_transient: number;
  resume_interrupted: boolean; model: string; effort: string; max_budget_usd: number; allow_web: boolean; confirm_deletes: boolean; confirm_installs: boolean; confirm_blender: boolean; auto_approve: boolean; output_dir: string;
  version_copy_limit_mb: number; reconcile_seconds: number; extra_readonly_paths: string[];
};
export type Load = {
  source: "windows" | "linux" | null; partial: boolean; interval: number; window: number; now: number; memory_total: number;
  samples: { at: number; cpu: number; memory: number; gpu?: number | null }[];
};
export type Heavy = {
  total_cores: number;
  items: { task_id: number; project_name: string; kind: "cpu" | "gpu"; program: string; since: string; cores: number | null }[];
};
export type Settings = {
  values: Preferences; folders: Record<string, Location>; output: Location & { default: boolean; problem: string | null }; server: { address: string; login_required: boolean; version: string; remote_access: boolean };
};

export type ChatHead = { id: number; project_id: number | null; title: string; updated_at: string; answering: boolean };
export type ChatMessage = {
  id: number; role: "user" | "assistant"; text: string; status: "running" | "done" | "failed" | "cancelled"; error: string | null; error_hint: string | null;
  activity: string | null; usage: Record<string, number> | null; cost_usd: number | null; created_at: string;
};
export type Chat = ChatHead & { messages: ChatMessage[] };

export type Move = { to: "storage" | "workspace"; phase: "counting" | "copying" | "checking" | "finishing" | "done"; done: number; total: number; files: number; error: string | null; active: boolean };
export type StorageOverview = {
  disk: { free: number; total: number; drive: string | null; wsl_disk: { path: string; size: number; used: number } | null };
  store_folder: Location; store_problem: string | null;
  projects: { id: number; name: string; archived: boolean; stored: boolean; folder: Location; move: Move | null }[];
};
export type Cleanable = {
  key: "drafts" | "frames" | "caches" | "temporary" | "versions"; files: number; size: number; digest: string;
  folders: { path: string; files: number; size: number }[]; more_folders: number;
};
export type ProjectStorage = { size: number; temporary: number; files: number; cleanable: Cleanable[] };

export class ApiError extends Error {
  constructor(message: string, public code: string, public status: number, public hint?: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; file?: Blob } = {}): Promise<T> {
  const method = init.method ?? (init.body === undefined ? "GET" : "POST");
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: init.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: init.file ?? (init.body === undefined ? undefined : JSON.stringify(init.body)),
    });
  } catch {
    throw new ApiError("The server is not responding.", "unreachable", 0, "Check that AI Video Studio is still running in its terminal.");
  }
  if (response.headers.get("content-type")?.startsWith("text/plain")) return (await response.text()) as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const problem = data?.error;
    throw new ApiError(problem?.message ?? `The server answered with status ${response.status}.`, problem?.code ?? "http", response.status, problem?.hint);
  }
  return data as T;
}

export function query(params: Record<string, string | number | boolean | null | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== null && value !== "" && value !== false) search.set(key, String(value));
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const streamUrl = (v: Video, download = false) => `/api/videos/${v.id}/stream${download ? "?download=true" : ""}`;
export const posterUrl = (v: Video) => `/api/videos/${v.id}/thumbnail?s=${v.size}`;
export const thumbUrl = (a: Asset) => `/api/assets/${a.id}/preview?v=${a.version}`;
export const contentUrl = (a: Asset, version?: number, download = false) => `/api/assets/${a.id}/content${query({ version, download })}`;
