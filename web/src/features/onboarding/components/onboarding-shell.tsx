import { createContext, useContext, type ReactNode } from "react";
import { Check, X } from "lucide-react";

import { FrameHeading, SplitFrame } from "@/components/split-frame";
import { formatUsd } from "@/features/organizations/spend-limit";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";

const DialogFrame = createContext<{ onClose: () => void; busy: boolean } | null>(null);

/** Presents the same onboarding steps in the dashboard, without its page-sized rail. */
export function OnboardingDialogFrame({
  children,
  onClose,
  busy,
}: {
  children: ReactNode;
  onClose: () => void;
  busy: boolean;
}) {
  return <DialogFrame.Provider value={{ onClose, busy }}>{children}</DialogFrame.Provider>;
}

/** Quick start sets up a ready-made assistant (in Telegram on the free trial); "own" hires an
 *  Agent the user configures. */
export type OnboardingPath = "quick" | "own";

function stepsFor(path: OnboardingPath, email: string, choosingTier: boolean, sharedBot: boolean) {
  return [
    { title: "Signed in", description: email },
    // Choosing a tier comes first in the same step, when there is one to choose.
    choosingTier
      ? { title: "Choose your tier", description: "Free, or a paid tier" }
      : { title: "Choose how to start", description: "Ready-made or your own" },
    path === "own"
      ? { title: "Set up your agent", description: "Template, runtime and model" }
      : sharedBot
        ? { title: "Connect Telegram", description: "Chat with your agent there" }
        : { title: "Set up your assistant", description: "Ready to chat on the web" },
    { title: "Connect Gmail", description: "Optional, read-only" },
    { title: "You're ready", description: path === "own" ? "Chat now, add channels later" : "Your agent says hi" },
  ];
}

/**
 * The frame every onboarding step sits in: the steps on the left, the step on the right,
 * its actions in the footer. Signing in is step 1, already done by the time it shows.
 */
export function OnboardingShell({
  step,
  path,
  email,
  creditUsd,
  title,
  subtitle,
  footerStart,
  footerEnd,
  children,
  choosingTier = false,
  sharedBot = true,
  planName = "Free trial",
}: {
  step: 1 | 2 | 3 | 4;
  path: OnboardingPath;
  email: string;
  creditUsd?: number | null;
  title: string;
  subtitle?: ReactNode;
  footerStart?: ReactNode;
  footerEnd?: ReactNode;
  children?: ReactNode;
  choosingTier?: boolean;
  /** Whether the quick start goes through the shared Telegram bot: the free trial's way to try it. */
  sharedBot?: boolean;
  /** What the credit card in the rail is titled: the free trial, or the paid tier. */
  planName?: string;
}) {
  const dialog = useContext(DialogFrame);
  const steps = stepsFor(path, email, choosingTier, sharedBot);
  if (dialog) {
    return (
      <Dialog
        open
        onOpenChange={(open) => {
          if (!open && !dialog.busy) dialog.onClose();
        }}
      >
        <DialogContent
          showCloseButton={false}
          aria-describedby={undefined}
          className="flex max-h-[90svh] w-[calc(100%-2rem)] max-w-4xl flex-col gap-0 overflow-hidden rounded-2xl border-0 p-0"
          style={{ background: "var(--bg-elev)" }}
          onEscapeKeyDown={(event) => {
            if (dialog.busy) event.preventDefault();
          }}
          onPointerDownOutside={(event) => {
            if (dialog.busy) event.preventDefault();
          }}
        >
          <header
            className="flex items-start justify-between gap-4 border-b px-6 py-5"
            style={{ borderColor: "var(--line)" }}
          >
            <div>
              <DialogTitle className="m-0 text-xl font-semibold tracking-tight">{title}</DialogTitle>
              {subtitle && (
                <p className="mb-0 mt-2 text-sm leading-relaxed" style={{ color: "var(--ink-3)" }}>
                  {subtitle}
                </p>
              )}
            </div>
            <button
              type="button"
              aria-label="Close hiring dialog"
              className="af-btn af-btn-ghost af-btn-icon"
              disabled={dialog.busy}
              onClick={dialog.onClose}
            >
              <X size={18} aria-hidden />
            </button>
          </header>
          <div className="overflow-y-auto p-6">{children}</div>
          <footer
            className="flex flex-wrap items-center gap-3 border-t px-6 py-4"
            style={{ borderColor: "var(--line)" }}
          >
            {footerStart}
            <div className="ml-auto flex max-w-full flex-wrap items-center justify-end gap-2.5">{footerEnd}</div>
          </footer>
        </DialogContent>
      </Dialog>
    );
  }
  return (
    <SplitFrame
      rail={
        <ol className="m-0 flex list-none flex-col p-0" aria-label="Progress">
          {steps.map((item, index) => (
            <li
              key={item.title}
              aria-current={index === step ? "step" : undefined}
              className="relative grid grid-cols-[28px_1fr] gap-x-3 pb-6 last:pb-0"
            >
              {index < steps.length - 1 && (
                <span
                  aria-hidden
                  className="absolute bottom-1 left-[13px] top-8 w-0.5 rounded-full"
                  style={{ background: index < step ? "var(--ink)" : "var(--line-strong)" }}
                />
              )}
              <StepNumber index={index} step={step} />
              <span
                className="pt-[3px] text-[13.5px] font-semibold"
                style={{ color: index <= step ? "var(--ink)" : "var(--ink-4)" }}
              >
                {item.title}
              </span>
              <span
                className="col-start-2 truncate text-[12px]"
                style={{ color: index === step ? "var(--ink-3)" : "var(--ink-4)" }}
              >
                {item.description}
              </span>
            </li>
          ))}
        </ol>
      }
      railCompact={
        <ol className="m-0 flex list-none gap-1.5 p-0" aria-hidden>
          {steps.map((item, index) => (
            <li key={item.title}>
              <StepNumber index={index} step={step} small />
            </li>
          ))}
        </ol>
      }
      railFooter={
        creditUsd != null && (
          <div
            className="rounded-xl border px-3 py-3 text-[12px]"
            style={{ background: "var(--bg-elev)", borderColor: "var(--line)", color: "var(--ink-3)" }}
          >
            <b className="mb-0.5 block text-[13px] font-semibold" style={{ color: "var(--ink)" }}>
              {planName}
            </b>
            {formatUsd(creditUsd)} credit
          </div>
        )
      }
      footer={
        <>
          {footerStart}
          <div className="ml-auto flex max-w-full flex-wrap items-center justify-end gap-2.5">{footerEnd}</div>
        </>
      }
    >
      <FrameHeading kicker={`Step ${step + 1} of ${steps.length}`} title={title}>
        {subtitle}
      </FrameHeading>
      {children}
    </SplitFrame>
  );
}

function StepNumber({ index, step, small = false }: { index: number; step: number; small?: boolean }) {
  const done = index < step;
  const current = index === step;
  return (
    <span
      className={`grid shrink-0 place-items-center rounded-full border-[1.5px] font-semibold ${small ? "size-[22px] text-[11px]" : "size-7 text-[12.5px]"}`}
      style={{
        background: done ? "var(--ink)" : "var(--bg-elev)",
        borderColor: done || current ? "var(--ink)" : "var(--line-strong)",
        color: done ? "var(--bg-elev)" : current ? "var(--ink)" : "var(--ink-4)",
        boxShadow: current && !small ? "0 0 0 4px var(--bg-sunken)" : undefined,
      }}
    >
      {done ? <Check width={13} height={13} strokeWidth={3} aria-hidden /> : index + 1}
    </span>
  );
}

export function StepAlert({ children }: { children: ReactNode }) {
  return (
    <p
      role="alert"
      className="m-0 rounded-lg px-3 py-2.5 text-[13px]"
      style={{ background: "var(--err-soft)", color: "var(--err)" }}
    >
      {children}
    </p>
  );
}

/** A spinner line for work the page is waiting on. */
export function StepStatus({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 flex items-center gap-2 text-[13.5px]" role="status" style={{ color: "var(--ink-2)" }}>
      <span
        aria-hidden
        className="size-3.5 shrink-0 animate-spin rounded-full border-2"
        style={{ borderColor: "var(--line-strong)", borderTopColor: "var(--ink-2)" }}
      />
      {children}
    </p>
  );
}
