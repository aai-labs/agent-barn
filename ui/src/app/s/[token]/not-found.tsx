import type { Metadata } from "next";
import { headers } from "next/headers";

import { UnavailablePage, unavailableTitle } from "@/features/shared-transcripts/transcript-document";

export const metadata: Metadata = {
  title: unavailableTitle("not-found"),
  robots: { index: false, follow: false, nocache: true },
  referrer: "no-referrer",
};

/** One page for every link that doesn't open, so it never says which reason applied. */
export default async function SharedTranscriptNotFound() {
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return <UnavailablePage reason="not-found" nonce={nonce} />;
}
