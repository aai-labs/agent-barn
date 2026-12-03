import { PublicSharedTranscriptSchema, type PublicSharedTranscript } from "./schemas";

const backendUrl = process.env.NEXT_PUBLIC_BACKEND_URL || "http://localhost:8000";

export type PublicTranscriptResult =
  | { kind: "found"; transcript: PublicSharedTranscript }
  | { kind: "not-found" }
  | { kind: "busy"; retryAfter: string };

/**
 * Reads a Shared Transcript as an anonymous visitor would: from the web app's server,
 * with no cookie or token, so the page never depends on dashboard credentials.
 */
export async function readPublicTranscript(token: string): Promise<PublicTranscriptResult> {
  const response = await fetch(
    `${backendUrl}/api/v1/public/shared-transcripts/${encodeURIComponent(token)}`,
    { cache: "no-store", credentials: "omit" },
  );
  if (response.status === 429) return { kind: "busy", retryAfter: response.headers.get("Retry-After") ?? "1" };
  if (!response.ok) return { kind: "not-found" };
  const parsed = PublicSharedTranscriptSchema.safeParse(await response.json());
  return parsed.success ? { kind: "found", transcript: parsed.data } : { kind: "not-found" };
}
