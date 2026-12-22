import { createFileRoute } from "@tanstack/react-router";

import {
  readPublicTranscript,
  type PublicTranscriptResult,
} from "@/features/shared-transcripts/read-public-transcript";
import { TranscriptPage, UnavailablePage, unavailableTitle } from "@/features/shared-transcripts/transcript-document";

/** A Share Link token's shape: `secrets.token_urlsafe(32)`. Anything else can't open a share. */
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{43}$/;

/** The public Share Link page: read by anyone holding the link, never with dashboard credentials. */
function SharedTranscriptPage() {
  const result = Route.useLoaderData();
  if (result.kind !== "found") return <UnavailablePage reason={result.kind} />;
  return <TranscriptPage transcript={result.transcript} />;
}

export const Route = createFileRoute("/s/$token")({
  // Checked here, so a typo or a probe never costs a call to the API.
  loader: ({ params }): Promise<PublicTranscriptResult> | PublicTranscriptResult =>
    TOKEN_SHAPE.test(params.token) ? readPublicTranscript(params.token) : { kind: "not-found" },
  // One read per visit: each read counts a view.
  staleTime: Infinity,
  preload: false,
  head: ({ loaderData }) => ({
    meta: [
      {
        title:
          loaderData?.kind === "found"
            ? `${loaderData.transcript.title} · Agent Barn`
            : unavailableTitle(loaderData?.kind ?? "not-found"),
      },
      { name: "robots", content: "noindex, nofollow, nocache" },
      { name: "referrer", content: "no-referrer" },
    ],
  }),
  component: SharedTranscriptPage,
});
