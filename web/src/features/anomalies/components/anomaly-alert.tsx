import type { ReactNode } from "react";
import { CircleAlert, Info } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

const TONES = {
  error: { color: "var(--err)", background: "var(--err-soft)", icon: CircleAlert, role: "alert" },
  notice: { color: "var(--warn)", background: "var(--warn-soft)", icon: Info, role: "note" },
} as const;

/** A failed change, or something the reader should know before acting, as a card with a
 * title saying what it is about and the detail beneath. */
export function AnomalyAlert({
  tone = "error",
  title,
  children,
}: {
  tone?: keyof typeof TONES;
  title: string;
  children?: ReactNode;
}) {
  const { color, background, icon: Icon, role } = TONES[tone];
  return (
    <Alert
      role={role}
      variant={tone === "error" ? "destructive" : "default"}
      className="rounded-xl px-4 py-3"
      style={{ background, color, borderColor: `color-mix(in srgb, ${color} 30%, transparent)` }}
    >
      <Icon aria-hidden className="size-4" />
      <AlertTitle className="text-[0.84rem]" style={{ color }}>
        {title}
      </AlertTitle>
      {children && (
        <AlertDescription className="text-[0.8125rem] leading-relaxed" style={{ color: "var(--ink-2)" }}>
          {children}
        </AlertDescription>
      )}
    </Alert>
  );
}

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}
