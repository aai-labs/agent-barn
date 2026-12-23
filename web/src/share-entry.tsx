import { Component, type ReactNode } from "react";
import { createRoot } from "react-dom/client";

import { PublicSharedTranscriptSchema } from "@/features/shared-transcripts/schemas";
import { TranscriptPage, UnavailablePage } from "@/features/shared-transcripts/transcript-document";

/**
 * The public Share Link page's own script, apart from the dashboard's. The API sends the
 * page (`api/domains/shared_transcripts/page.py`) with what it read in a data block; this
 * draws it. Nothing is fetched and no dashboard code or credential is loaded.
 */
const data = document.getElementById("share-data");
// The page's stylesheet is allowed by the nonce the API put on the data block.
const nonce = (data as HTMLScriptElement | null)?.nonce || undefined;

function page() {
  let read: unknown;
  try {
    read = JSON.parse(data?.textContent ?? "");
  } catch {
    return <UnavailablePage reason="down" nonce={nonce} />;
  }
  const { kind, transcript } = (read ?? {}) as { kind?: unknown; transcript?: unknown };
  if (kind === "not-found" || kind === "busy") return <UnavailablePage reason={kind} nonce={nonce} />;
  const parsed = PublicSharedTranscriptSchema.safeParse(transcript);
  // A transcript the page can't read is the API's fault, not a missing link.
  if (kind !== "found" || !parsed.success) return <UnavailablePage reason="down" nonce={nonce} />;
  return <TranscriptPage transcript={parsed.data} nonce={nonce} />;
}

/** Data the page can read but not draw is the API's fault too: say so instead of a blank page. */
class DrawOrUnavailable extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <UnavailablePage reason="down" nonce={nonce} /> : this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(<DrawOrUnavailable>{page()}</DrawOrUnavailable>);
