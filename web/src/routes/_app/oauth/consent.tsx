import { createFileRoute } from "@tanstack/react-router";

import { firstValue } from "@/auth/return-path";
import { ConsentPage } from "@/features/connected-apps/components/consent-page";

function OAuthConsentPage() {
  const { request } = Route.useSearch() as Record<string, string | string[] | undefined>;
  return <ConsentPage requestId={firstValue(request) ?? null} />;
}

export const Route = createFileRoute("/_app/oauth/consent")({
  component: OAuthConsentPage,
});
