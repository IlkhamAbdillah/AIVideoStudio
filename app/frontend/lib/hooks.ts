"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { toast } from "sonner";
import useSWR, { mutate } from "swr";
import { api, ApiError } from "./api";

export function useApi<T>(path: string | null, options: { every?: number | ((latest: T | undefined) => number) } = {}) {
  return useSWR<T, ApiError>(path, (key: string) => api<T>(key), { keepPreviousData: true, shouldRetryOnError: false, refreshInterval: options.every ?? 0 });
}

/** Load everything again whose address starts with one of these prefixes. */
export const refresh = (...prefixes: string[]) => mutate((key) => typeof key === "string" && prefixes.some((p) => key.startsWith(p)));

// ---- live updates: one Server-Sent Events connection for the whole page ----

export type LiveEvent = { type: string; task_id?: number; project_id?: number | null; status?: string };
const AFFECTED: Record<string, string[]> = {
  task: ["/tasks", "/projects", "/overview", "/approvals", "/activity"],
  assets: ["/assets", "/projects", "/activity"],
  videos: ["/projects", "/overview", "/tasks"],
  project: ["/projects", "/overview", "/activity", "/storage"],
  chat: ["/chats"],
  rules: ["/rules", "/projects"],
  global_library: ["/library"],
  heavy: ["/heavy"],
  approvals: ["/approvals", "/overview", "/tasks"],
  resync: ["/"],
};
const listeners = new Set<(event: LiveEvent) => void>();
const watchers = new Set<() => void>();
let source: EventSource | null = null;
let connected = false;
let waiting = new Set<string>();
let timer: ReturnType<typeof setTimeout> | null = null;
let loaded = 0;

function setConnected(value: boolean) {
  if (value === connected) return;
  connected = value;
  watchers.forEach((notify) => notify());
}

export function connectLive() {
  if (source) return;
  source = new EventSource("/api/events");
  source.onerror = () => setConnected(false); // the browser reconnects by itself
  source.onmessage = (message) => {
    const event = JSON.parse(message.data) as LiveEvent;
    if (event.type === "hello") {
      if (!connected) void refresh("/"); // something may have changed while we were away
      setConnected(true);
    }
    listeners.forEach((listener) => listener(event));
    AFFECTED[event.type]?.forEach((prefix) => waiting.add(prefix));
    if (waiting.size && !timer) {
      timer = setTimeout(() => {
        void refresh(...waiting);
        waiting = new Set();
        timer = null;
        loaded = Date.now();
        // At once after a quiet moment, and about once a second while much is happening.
      }, Math.max(150, loaded + 1000 - Date.now()));
    }
  };
}

export const useConnected = () =>
  useSyncExternalStore((notify) => (watchers.add(notify), () => void watchers.delete(notify)), () => connected, () => true);

export function useLive(listener: (event: LiveEvent) => void) {
  useEffect(() => {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  }, [listener]);
}

/** The current time, updated every second while `active`. For running durations. */
export function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const interval = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(interval);
  }, [active]);
  return now;
}

export function reportError(error: unknown) {
  const hint = error instanceof ApiError ? error.hint : undefined;
  toast.error(error instanceof Error ? error.message : "Something went wrong.", { description: hint, duration: 8000 });
}

/** Runs a change, tracks the busy state and shows failures. */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async <T,>(name: string, task: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(name);
    try {
      const result = await task();
      if (success) toast.success(success);
      return result;
    } catch (error) {
      reportError(error);
      return undefined;
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, run };
}
