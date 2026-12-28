import type { ReactNode } from "react";

export function UsagePageHeader({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mb-6">
      <h1 className="m-0 text-[2rem] font-semibold tracking-[-0.025em]" style={{ color: "var(--ink)" }}>
        {title}
      </h1>
      <p className="mb-0 mt-1 text-[0.9rem]" style={{ color: "var(--ink-3)" }}>
        {children}
      </p>
    </div>
  );
}
