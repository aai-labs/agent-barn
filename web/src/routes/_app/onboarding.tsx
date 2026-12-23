import { createFileRoute } from "@tanstack/react-router";
import { Suspense } from "react";

import { OnboardingFlow } from "@/features/onboarding/components/onboarding-flow";

function OnboardingPage() {
  // The flow reads the tier picked on the pricing page from the address.
  return (
    <Suspense>
      <OnboardingFlow />
    </Suspense>
  );
}

export const Route = createFileRoute("/_app/onboarding")({
  component: OnboardingPage,
  head: () => ({ meta: [{ title: "Get started | Agent Barn" }] }),
});
