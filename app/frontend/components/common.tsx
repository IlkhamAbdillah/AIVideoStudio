"use client";

import { Check, ChevronRight, Copy, FolderOpen, Loader2, TriangleAlert } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";
import { cn } from "cn";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, query, type ApiError, type Location } from "@/lib/api";
import { useAction } from "@/lib/hooks";

export function PageHeader({ title, children, note }: { title: React.ReactNode; note?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight text-balance">{title}</h1>
        {note && <div className="mt-1 max-w-[70ch] text-muted-foreground">{note}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  );
}

/** A title that shows its text only after a click. Nothing of the text is visible before. */
export function Fold({ title, children, className }: { title: React.ReactNode; children: React.ReactNode; className?: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)} className={cn("group flex max-w-full items-start gap-1 rounded text-left hover:text-foreground", className)}>
        <ChevronRight className={cn("mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-hover:text-foreground", open && "rotate-90")} aria-hidden />
        <span className="min-w-0 break-words">{title}</span>
      </button>
      <div id={id} hidden={!open} className="mt-1 max-w-[80ch] pl-5 break-words whitespace-pre-wrap text-muted-foreground">{open && children}</div>
    </>
  );
}

export function Section({ title, action, children, className }: { title: string; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("min-w-0", className)}>
      <div className="mb-3 flex min-h-7 items-center justify-between gap-3">
        <h2 className="font-medium">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

export const Panel = ({ className, ...props }: React.ComponentProps<"div">) => <div className={cn("rounded-lg border bg-card", className)} {...props} />;

export function Empty({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-lg border border-dashed px-5 py-6 text-muted-foreground">
      <p className="max-w-[60ch]">{children}</p>
      {action}
    </div>
  );
}

export function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} className="h-16 w-full rounded-lg" />)}
    </div>
  );
}

export function Problem({ error, retry }: { error: ApiError; retry?: () => void }) {
  return (
    <Notice tone="destructive" title={error.message} action={retry && <Button size="sm" variant="outline" onClick={retry}>Try again</Button>}>
      {error.hint}
    </Notice>
  );
}

const TONES = {
  destructive: "border-destructive/35 bg-destructive/8 [&_svg.lead]:text-destructive",
  attention: "border-attention/35 bg-attention/8 [&_svg.lead]:text-attention",
  neutral: "bg-card [&_svg.lead]:text-muted-foreground",
};

export function Notice({ tone = "neutral", title, children, action }: {
  tone?: keyof typeof TONES; title: React.ReactNode; children?: React.ReactNode; action?: React.ReactNode;
}) {
  return (
    <div className={cn("flex flex-wrap items-start gap-3 rounded-lg border px-4 py-3", TONES[tone])} role={tone === "neutral" ? undefined : "alert"}>
      <TriangleAlert className="lead mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 basis-60">
        <div className="font-medium break-words">{title}</div>
        {children && <div className="mt-1 max-w-[80ch] break-words text-muted-foreground">{children}</div>}
      </div>
      {action}
    </div>
  );
}

export function CopyButton({ text, label = "Copy path", small }: { text: string; label?: string; small?: boolean }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      size={small ? "icon-sm" : "sm"} variant={small ? "ghost" : "outline"} aria-label={small ? label : undefined} title={label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {
          toast.error("The browser did not allow copying.", { description: text });
        }
      }}
    >
      {done ? <Check className="text-success" /> : <Copy />}
      {!small && label}
    </Button>
  );
}

export function OpenFolder({ projectId, path = "", label = "Open folder" }: { projectId: number; path?: string; label?: string }) {
  const { busy, run } = useAction();
  return (
    <Button
      size="sm" variant="outline" disabled={!!busy}
      onClick={() => run("open", () => api(`/projects/${projectId}/open-folder${query({ path })}`, { method: "POST" }), "Opened in the file manager")}
    >
      {busy ? <Loader2 className="animate-spin" /> : <FolderOpen />} {label}
    </Button>
  );
}

/** Opens the output folder, the part of one project, or the copy of one video. */
export function OpenOutput({ projectId, videoId, label = "Open output folder" }: { projectId?: number; videoId?: number; label?: string }) {
  const { busy, run } = useAction();
  return (
    <Button
      size="sm" variant="outline" disabled={!!busy}
      onClick={() => run("open", () => api(`/output-folder/open${query({ project_id: projectId, video_id: videoId })}`, { method: "POST" }), "Opened in the file manager")}
    >
      {busy ? <Loader2 className="animate-spin" /> : <FolderOpen />} {label}
    </Button>
  );
}

/** The place of a file on disk, with the Windows form under WSL. */
export function PathLine({ location }: { location: Location }) {
  const text = location.windows_path ?? location.path;
  return (
    <div className="flex min-w-0 items-center gap-1">
      <code className="min-w-0 truncate rounded bg-muted px-2 py-1 font-mono text-xs text-muted-foreground" title={text}>{text}</code>
      <CopyButton text={text} small />
    </div>
  );
}

export function Confirm({ open, onClose, title, children, action, onConfirm, destructive, disabled }: {
  open: boolean; onClose: () => void; title: string; children: React.ReactNode; action: string; onConfirm: () => void; destructive?: boolean; disabled?: boolean;
}) {
  return (
    <AlertDialog open={open} onOpenChange={(value) => !value && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription render={<div />}>{children}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction variant={destructive ? "destructive" : "default"} disabled={disabled} onClick={() => { onConfirm(); onClose(); }}>{action}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function Field({ label, hint, children, className }: { label: string; hint?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <label className={cn("block space-y-1.5", className)}>
      <span className="block font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

export function Facts({ items }: { items: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
      {items.filter(([, value]) => value !== null && value !== undefined && value !== "" && value !== false).map(([name, value]) => (
        <div key={name} className="contents">
          <dt className="text-muted-foreground">{name}</dt>
          <dd className="min-w-0 break-words tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
