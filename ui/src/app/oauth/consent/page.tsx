import { ConsentPage } from "@/features/connected-apps/components/consent-page";

export default async function OAuthConsentPage({ searchParams }: { searchParams: Promise<{ request?: string }> }) {
  const { request } = await searchParams;
  return <ConsentPage requestId={request ?? null} />;
}
