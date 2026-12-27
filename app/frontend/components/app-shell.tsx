"use client";

import { Activity, FolderKanban, HardDrive, Images, LibraryBig, LayoutDashboard, ListOrdered, Menu, MessageSquare, Plug, ScrollText, Settings, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { cn } from "cn";
import { Approvals } from "@/components/approvals";
import { Notice } from "@/components/common";
import { HeavyWork } from "@/components/heavy";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, type Check, type Task } from "@/lib/api";
import { connectLive, refresh, useAction, useApi, useConnected } from "@/lib/hooks";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/projects", label: "Projects", icon: FolderKanban, also: "/project" },
  { href: "/chat", label: "Global chat", icon: MessageSquare },
  { href: "/queue", label: "Production queue", icon: ListOrdered, also: "/task" },
  { href: "/assets", label: "Asset library", icon: Images },
  { href: "/library", label: "Global library", icon: LibraryBig },
  { href: "/rules", label: "Global rules", icon: ScrollText },
  { href: "/activity", label: "Activity logs", icon: Activity },
  { href: "/storage", label: "Storage", icon: HardDrive },
  { href: "/integrations", label: "Integrations", icon: Plug },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { data, error, mutate } = useApi<{ signed_in: boolean }>("/auth/session");
  if (error) return <Centered><Notice tone="destructive" title={error.message} action={<Button size="sm" onClick={() => mutate()}>Try again</Button>}>{error.hint}</Notice></Centered>;
  if (!data) return null;
  if (!data.signed_in) return <Login onDone={() => mutate()} />;
  return <Frame>{children}</Frame>;
}

const Centered = ({ children }: { children: React.ReactNode }) => (
  <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center gap-5 p-6">{children}</main>
);

function Login({ onDone }: { onDone: () => void }) {
  const [key, setKey] = useState("");
  const { busy, run } = useAction();
  return (
    <Centered>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">AI Video Studio</h1>
        <p className="mt-2 text-muted-foreground">
          Enter the access key once in this browser. The terminal shows a sign-in link when the app starts. The key is also in the file <code className="font-mono text-xs">config/access_key</code>.
        </p>
      </div>
      <form
        className="flex gap-2"
        onSubmit={async (event) => {
          event.preventDefault();
          if (await run("login", () => api("/auth/login", { body: { key: key.trim() } }))) onDone();
        }}
      >
        <Input type="password" autoComplete="off" aria-label="Access key" placeholder="Access key" value={key} onChange={(e) => setKey(e.target.value)} required />
        <Button type="submit" disabled={!!busy}>Sign in</Button>
      </form>
    </Centered>
  );
}

function Frame({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const connected = useConnected();
  const { data: active } = useApi<{ tasks: Task[] }>("/tasks?state=active&limit=100");
  const running = active?.tasks.filter((t) => t.status !== "queued") ?? [];
  const waiting = (active?.tasks.length ?? 0) - running.length;
  useEffect(connectLive, []);
  return (
    <div className="min-h-dvh md:pl-56">
      <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2">Skip to content</a>
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b bg-background px-4 md:hidden">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="sidebar" aria-label="Menu" className="-ml-2 rounded-md p-2 hover:bg-accent">
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
        <span className="font-medium">AI Video Studio</span>
      </header>
      {open && <div className="fixed inset-0 top-14 z-30 bg-black/60 md:hidden" onClick={() => setOpen(false)} aria-hidden />}
      <aside id="sidebar" className={cn("fixed inset-y-0 left-0 z-40 flex w-56 flex-col border-r bg-sidebar max-md:top-14", !open && "max-md:hidden")}>
        <Link href="/" className="px-5 pt-5 pb-4 font-semibold tracking-tight max-md:hidden">AI Video Studio</Link>
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 max-md:pt-3" aria-label="Main">
          {NAV.map(({ href, label, icon: Icon, also }) => {
            const current = pathname === href || pathname === also;
            return (
              <Link
                key={href} href={href} onClick={() => setOpen(false)} aria-current={current ? "page" : undefined}
                className={cn("flex h-9 items-center gap-2.5 rounded-md px-3 text-muted-foreground hover:bg-accent hover:text-foreground", current && "bg-accent text-foreground")}
              >
                <Icon className="size-4" aria-hidden /> {label}
                {href === "/queue" && !!active?.tasks.length && <span className="ml-auto text-xs tabular-nums">{active.tasks.length}</span>}
              </Link>
            );
          })}
        </nav>
        <div className="border-t px-5 py-3 text-xs" role="status">
          {!connected ? (
            <span className="text-destructive">Connection lost. Trying again…</span>
          ) : running.length ? (
            <Link href={running.length === 1 ? `/task?id=${running[0].id}` : "/queue"} className="block text-live hover:underline">
              Claude is working on {running.length === 1 ? running[0].project_name : `${running.length} tasks`}
            </Link>
          ) : (
            <span className="text-muted-foreground">{waiting ? `${waiting} waiting` : "Claude is idle"}</span>
          )}
        </div>
      </aside>
      <main id="main" className="mx-auto max-w-6xl space-y-6 px-4 py-6 md:px-8 md:py-8">
        <SetupProblem />
        <Approvals />
        <HeavyWork />
        <div>{children}</div>
      </main>
    </div>
  );
}

function SetupProblem() {
  const { data } = useApi<{ ready: boolean; checks: Check[] }>("/setup", { every: 60_000 });
  const { busy, run } = useAction();
  if (!data || data.ready) return null;
  return data.checks.filter((c) => c.status === "fail").map((c) => (
    <Notice
      key={c.id} tone="destructive" title={`${c.label}: ${c.detail}`}
      action={<Button size="sm" variant="outline" disabled={!!busy} onClick={() => run("check", async () => { await api("/setup?refresh=true"); await refresh("/setup", "/diagnostics"); })}>Check again</Button>}
    >
      Tasks cannot run until this is solved. {c.fix}
    </Notice>
  ));
}
