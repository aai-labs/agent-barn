import type { Metadata } from "next";
import { headers } from "next/headers";
import { notFound } from "next/navigation";

import { readPublicTranscript } from "@/features/shared-transcripts/server";
import { TranscriptPage, UnavailablePage, unavailableTitle } from "@/features/shared-transcripts/transcript-document";

type Props = { params: Promise<{ token: string }> };

const NOINDEX = { index: false, follow: false, nocache: true } as const;

/** A Share Link token's shape: `secrets.token_urlsafe(32)`. Anything else can't open a share. */
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{43}$/;

/** The unfurl card: the title and the Agent's name, never message text. */
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params;
  if (!TOKEN_SHAPE.test(token)) return { title: unavailableTitle("not-found"), robots: NOINDEX, referrer: "no-referrer" };
  const result = await readPublicTranscript(token);
  if (result.kind !== "found") {
    return { title: unavailableTitle(result.kind), robots: NOINDEX, referrer: "no-referrer" };
  }
  const { title, agent_name: agentName } = result.transcript;
  const description = `A conversation with ${agentName}, shared from Agent Barn.`;
  const card = {
    url: `${await requestOrigin()}/share-card.png`,
    width: 1200,
    height: 630,
    alt: "A conversation shared from Agent Barn",
  };
  return {
    title: `${title} · Agent Barn`,
    description,
    robots: NOINDEX,
    referrer: "no-referrer",
    openGraph: { title, description, siteName: "Agent Barn", type: "article", images: [card] },
    twitter: { card: "summary_large_image", title, description, images: [card] },
  };
}

/**
 * The public Share Link page. Busy and unavailable answer 200, since a page can't set
 * another status; an unknown, revoked or taken-down link is 404.
 */
export default async function SharedTranscriptPage({ params }: Props) {
  const { token } = await params;
  // Checked here too, so a typo or a probe never costs a call to the API.
  if (!TOKEN_SHAPE.test(token)) notFound();
  const [result, nonce] = await Promise.all([readPublicTranscript(token), requestNonce()]);
  if (result.kind === "not-found") notFound();
  if (result.kind !== "found") return <UnavailablePage reason={result.kind} nonce={nonce} />;
  return <TranscriptPage transcript={result.transcript} nonce={nonce} />;
}

async function requestNonce(): Promise<string | undefined> {
  return (await headers()).get("x-nonce") ?? undefined;
}

/**
 * The origin the reader used, from the Host the ingress forwards, for the unfurl image's
 * absolute URL. Responses are no-store, so a forged Host only reaches the client that sent it.
 */
async function requestOrigin(): Promise<string> {
  const requestHeaders = await headers();
  const host = requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host") ?? "localhost";
  const protocol = requestHeaders.get("x-forwarded-proto") ?? "http";
  return `${protocol.split(",")[0].trim()}://${host.split(",")[0].trim()}`;
}
