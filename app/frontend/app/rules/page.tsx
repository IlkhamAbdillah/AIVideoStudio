"use client";

import Link from "next/link";
import { Loading, PageHeader, PathLine, Problem } from "@/components/common";
import { RuleFiles } from "@/components/rules";
import type { Location, Rule } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function GlobalRules() {
  const { data, error, mutate } = useApi<{ rules: Rule[]; folder: Location }>("/rules/global");
  return (
    <>
      <PageHeader title="Global rules" note={<>These apply to every project and rank above project rules and scene instructions. To name a character or other material of the <Link href="/library" className="underline underline-offset-3 hover:text-foreground">global library</Link>, write its reference, for example global_library/characters/budi/. Saving keeps the earlier version. Tasks that are already running keep the rules they started with.</>} />
      {error ? <Problem error={error} retry={() => mutate()} /> : !data ? <Loading /> : <div className="space-y-4"><RuleFiles rules={data.rules} base="/rules/global" /><PathLine location={data.folder} /></div>}
    </>
  );
}
