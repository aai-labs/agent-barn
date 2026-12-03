import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { PublicTranscript, TranscriptUnavailable } from "@/features/shared-transcripts/components/public-transcript";
import { readPublicTranscript } from "@/features/shared-transcripts/server";

type Props = { params: Promise<{ token: string }> };

const NOINDEX = { index: false, follow: false, nocache: true } as const;

/** The unfurl card: title and Agent name only, never message text. */
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params;
  const result = await readPublicTranscript(token);
  if (result.kind !== "found") {
    return { title: "Shared chat · Agent Barn", robots: NOINDEX };
  }
  const { title, agent_name: agentName } = result.transcript;
  const description = `A conversation with ${agentName}, shared from Agent Barn.`;
  return {
    title: `${title} · Agent Barn`,
    description,
    robots: NOINDEX,
    referrer: "no-referrer",
    openGraph: { title, description, siteName: "Agent Barn", type: "article" },
    twitter: { card: "summary_large_image", title, description },
  };
}

export default async function SharedTranscriptPage({ params }: Props) {
  const { token } = await params;
  const result = await readPublicTranscript(token);
  if (result.kind === "not-found") notFound();
  if (result.kind === "busy") return <TranscriptUnavailable busy />;
  return <PublicTranscript transcript={result.transcript} />;
}
