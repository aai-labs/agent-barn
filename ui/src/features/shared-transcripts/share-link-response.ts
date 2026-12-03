import type { NextRequest } from "next/server";

import { cachedRender, renderCacheKey } from "./render-cache";
import { readPublicTranscript } from "./server";
import {
  downloadFilename,
  transcriptDocument,
  transcriptHeaders,
  unavailableDocument,
  type TranscriptVariant,
} from "./transcript-document";

/** Answers /s/{token} and /s/{token}/download with the standalone transcript document. */
export async function shareLinkResponse(
  request: NextRequest,
  token: string,
  variant: TranscriptVariant,
): Promise<Response> {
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
  const { html, policy } = await cachedRender(renderCacheKey([variant, origin, token, result.transcript]), () =>
    transcriptDocument(result.transcript, { origin, token, variant }),
  );
  const extra: Record<string, string> =
    variant === "download"
      ? { "Content-Disposition": `attachment; filename="${downloadFilename(result.transcript.title)}"` }
      : {};
  return new Response(html, { status: 200, headers: transcriptHeaders(extra, policy) });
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
