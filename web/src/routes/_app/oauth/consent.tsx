import { createFileRoute } from "@tanstack/react-router";

import { z } from "zod";
import { text } from "@/shared/search";
import { ConsentPage } from "@/features/connected-apps/components/consent-page";

function OAuthConsentPage() {
  const { request } = Route.useSearch();
  return <ConsentPage requestId={request ?? null} />;
}

export const Route = createFileRoute("/_app/oauth/consent")({
  validateSearch: z.object({ request: text }),
  component: OAuthConsentPage,
});
