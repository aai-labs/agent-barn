import type { NextRequest } from "next/server";

import { shareLinkResponse } from "@/features/shared-transcripts/share-link-response";

/** The same Share Link document, served as a file to save. */
export async function GET(request: NextRequest, { params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return shareLinkResponse(request, token, "download");
}
