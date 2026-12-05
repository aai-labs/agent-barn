import type { NextRequest } from "next/server";

import { cachedRender, renderCacheKey } from "./render-cache";
import { readPublicTranscript } from "./server";
import { transcriptDocument, transcriptHeaders, unavailableDocument } from "./transcript-document";

/** Answers /s/{token} with the standalone transcript document. */
export async function shareLinkResponse(request: NextRequest, token: string): Promise<Response> {
  const result = await readPublicTranscript(token);
  if (result.kind === "not-found") {
    return new Response(await unavailableDocument("not-found"), { status: 404, headers: transcriptHeaders() });
  }
  if (result.kind === "down") {
    return new Response(await unavailableDocument("down"), {
      status: 503,
      headers: transcriptHeaders({ "Retry-After": "30" }),
    });
  }
  if (result.kind === "busy") {
    return new Response(await unavailableDocument("busy"), {
      status: 429,
      headers: transcriptHeaders({ "Retry-After": result.retryAfter }),
    });
  }
  const origin = requestOrigin(request);
  try {
    const { html, policy } = await cachedRender(renderCacheKey([origin, token, result.transcript]), () =>
      transcriptDocument(result.transcript, { origin }),
    );
    return new Response(html, { status: 200, headers: transcriptHeaders({}, policy) });
  } catch (error) {
    console.error("Could not render a Shared Transcript", error);
    return new Response(await unavailableDocument("down"), {
      status: 503,
      headers: transcriptHeaders({ "Retry-After": "30" }),
    });
  }
}

/**
 * The origin the reader used, from the Host the ingress forwards. Next's own request URL
 * can name a different host (the dev server reports "localhost" for 127.0.0.1). Responses
 * are no-store, so a forged Host only ever reaches the client that sent it.
 */
function requestOrigin(request: NextRequest): string {
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host") ?? request.nextUrl.host;
  const protocol = request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.replace(/:$/, "");
  return `${protocol.split(",")[0].trim()}://${host.split(",")[0].trim()}`;
}
