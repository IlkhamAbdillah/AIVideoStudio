import { Button } from "@/components/ui/button";

export function Pager({ total, offset, size, onChange }: { total: number; offset: number; size: number; onChange: (offset: number) => void }) {
  if (total <= size && !offset) return null;
  return (
    <div className="flex items-center gap-3 text-muted-foreground">
      <Button size="sm" variant="outline" disabled={!offset} onClick={() => onChange(Math.max(0, offset - size))}>Previous</Button>
      <span className="tabular-nums">{Math.min(offset + 1, total)} to {Math.min(offset + size, total)} of {total}</span>
      <Button size="sm" variant="outline" disabled={offset + size >= total} onClick={() => onChange(offset + size)}>Next</Button>
    </div>
  );
}
