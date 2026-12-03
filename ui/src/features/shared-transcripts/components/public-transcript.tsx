import type { PublicSharedTranscript } from "../schemas";
import { formatShareDate, platformLabel } from "../utils";
import { TranscriptMessageBody } from "./transcript-message-body";

/** The read-only Shared Transcript page. A Server Component: it ships no code of its own. */
export function PublicTranscript({ transcript }: { transcript: PublicSharedTranscript }) {
  return (
    <div className="flex min-h-screen flex-col bg-(--bg) text-(--ink)">
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 pt-10 pb-16 sm:px-6">
        <header className="mb-8 border-b border-(--line) pb-6">
          <div className="mb-3 flex flex-wrap items-center gap-2 text-[0.8125rem] text-(--ink-3)">
            <span className="rounded-full border border-(--line) bg-(--bg-soft) px-2.5 py-0.5 font-medium text-(--ink-2)">
              {platformLabel(transcript.platform_key)}
            </span>
            <span>Shared {formatShareDate(transcript.shared_at)}</span>
          </div>
          <h1 className="text-[1.5rem] leading-tight font-semibold tracking-tight">{transcript.title}</h1>
          <p className="mt-1.5 text-[0.9375rem] text-(--ink-3)">
            A conversation with <span className="font-medium text-(--ink-2)">{transcript.agent_name}</span>
          </p>
        </header>

        <ol className="flex flex-col gap-5" aria-label="Messages">
          {transcript.messages.map((message, index) => (
            <li key={index} className={message.from_agent ? "pr-6 sm:pr-16" : "pl-6 sm:pl-16"}>
              <div className="mb-1 text-[0.75rem] font-medium text-(--ink-3)">{message.sender_label}</div>
              <div
                className={
                  message.from_agent
                    ? "rounded-2xl border border-(--line) bg-white px-4 py-3 text-[0.9375rem] leading-relaxed dark:bg-transparent"
                    : "rounded-2xl bg-(--bg-soft) px-4 py-3 text-[0.9375rem] leading-relaxed"
                }
              >
                <TranscriptMessageBody content={message.content} />
              </div>
            </li>
          ))}
        </ol>
      </main>

      <footer className="border-t border-(--line) px-4 py-6 text-center text-[0.8125rem] text-(--ink-3)">
        <p>Built on Agent Barn</p>
        {transcript.show_signup_cta && (
          <p className="mt-2">
            <a href="/signup" className="font-medium text-(--ink) underline underline-offset-4">
              Create your own agent — sign up free
            </a>
          </p>
        )}
      </footer>
    </div>
  );
}

export function TranscriptUnavailable({ busy }: { busy: boolean }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-(--bg) px-6 text-center text-(--ink)">
      <h1 className="mb-2 text-[1.375rem] font-semibold tracking-tight">
        {busy ? "This page is busy" : "Shared chat not found"}
      </h1>
      <p className="max-w-sm text-[0.9375rem] text-(--ink-3)">
        {busy
          ? "Too many people are reading it right now. Try again in a moment."
          : "The link may be mistyped, or the chat is no longer shared."}
      </p>
    </div>
  );
}
