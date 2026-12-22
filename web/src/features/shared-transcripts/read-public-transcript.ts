import { PublicSharedTranscriptSchema, type PublicSharedTranscript } from "./schemas";

const READ_TIMEOUT_MS = 10_000;

export type PublicTranscriptResult =
  | { kind: "found"; transcript: PublicSharedTranscript }
  | { kind: "not-found" }
  | { kind: "busy" }
  | { kind: "down" };

/**
 * Reads a Shared Transcript as an anonymous visitor would: with no cookie or token, so
 * the page never depends on dashboard credentials. The route's loader calls it once per
 * visit, so the page and its title read once and count one view.
 */
export async function readPublicTranscript(token: string): Promise<PublicTranscriptResult> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/public/shared-transcripts/${encodeURIComponent(token)}`, {
      cache: "no-store",
      referrerPolicy: "no-referrer",
      credentials: "omit",
      signal: AbortSignal.timeout(READ_TIMEOUT_MS),
    });
  } catch {
    // The API can't be reached or didn't answer in time: say so, rather than claim the
    // link doesn't exist.
    return { kind: "down" };
  }
  if (response.status === 429) return { kind: "busy" };
  if (response.status >= 500) return { kind: "down" };
  if (!response.ok) return { kind: "not-found" };
  // A 200 the page can't read is the API's fault, not a missing link.
  const body: unknown = await response.json().catch(() => undefined);
  const parsed = PublicSharedTranscriptSchema.safeParse(body);
  return parsed.success ? { kind: "found", transcript: parsed.data } : { kind: "down" };
}
