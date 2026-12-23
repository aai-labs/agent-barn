import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";

import { OnboardingFlow } from "@/features/onboarding/components/onboarding-flow";

function OnboardingPage() {
  return <OnboardingFlow />;
}

export const Route = createFileRoute("/_app/onboarding")({
  // The tier picked on the pricing page, the page to return to, and how a subscription checkout went.
  validateSearch: z.object({ tier: text, next: text, subscription: text }),
  component: OnboardingPage,
  head: () => ({ meta: [{ title: "Get started | Agent Barn" }] }),
});
