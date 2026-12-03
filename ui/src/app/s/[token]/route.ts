import type { NextRequest } from "next/server";

import { shareLinkResponse } from "@/features/shared-transcripts/share-link-response";

/** The public Share Link page: a standalone HTML document with no script. */
export async function GET(request: NextRequest, { params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return shareLinkResponse(request, token, "page");
}
