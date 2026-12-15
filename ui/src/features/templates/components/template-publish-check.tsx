"use client";

import type { ReactNode } from "react";

import { useTemplateCheck } from "../hooks/use-template-check";
import type { TemplateScopeRef } from "../scope";
import { conflictCount, conflictPlace } from "../utils";

export function TemplatePublishCheck({
  scope,
  templateKey,
}: {
  scope: TemplateScopeRef;
  templateKey: string;
}) {
  const { check, checkError } = useTemplateCheck(scope, templateKey, "draft");
  if (checkError) return <Notice title="Couldn&apos;t load the conflict check." />;
  if (!check) return null;
  if (check.status === "QUEUED" || check.status === "RUNNING") {
    return <Notice title="The check hasn&apos;t finished." />;
  }
  if (check.status !== "SUCCEEDED") {
    return <Notice title="This text hasn&apos;t been checked." />;
  }
  const open = check.conflicts.filter((conflict) => !conflict.dismissed);
  if (open.length === 0) return null;
  return (
    <Notice title={conflictCount(open.length)} warning>
      <ul
        className="mt-1 mb-0 max-h-40 list-none overflow-y-auto p-0 font-mono text-[12px] leading-[1.6]"
        style={{ color: "var(--ink-2)" }}
      >
        {open.map((conflict) => (
          <li key={`${conflict.id}:${conflict.firstLine}`}>{conflictPlace(conflict)}</li>
        ))}
      </ul>
    </Notice>
  );
}

function Notice({
  title,
  warning = false,
  children,
}: {
  title: string;
  warning?: boolean;
  children?: ReactNode;
}) {
  return (
    <section
      aria-label="Conflict check"
      className="mt-5 rounded-xl px-4 py-3"
      style={{
        background: warning ? "var(--warn-soft)" : "var(--bg-soft)",
        border: "1px solid var(--line)",
      }}
    >
      <div className="text-[12.5px] font-semibold" style={{ color: "var(--ink-2)" }}>
        {title}
      </div>
      {children}
    </section>
  );
}
