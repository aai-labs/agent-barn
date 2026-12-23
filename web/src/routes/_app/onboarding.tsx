import { createFileRoute, redirect } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";

import { AccountOpeningScreen } from "@/features/onboarding/components/account-opening-screen";
import { OnboardingFlow } from "@/features/onboarding/components/onboarding-flow";
import { onboardingQuery } from "@/features/onboarding/hooks/use-onboarding";
import { forgetOnboardingReturnPath, rememberOnboardingReturnPath } from "@/features/onboarding/onboarding-return-path";

function OnboardingPage() {
  return <OnboardingFlow />;
}

export const Route = createFileRoute("/_app/onboarding")({
  // The tier picked on the pricing page, the page to return to, and how a subscription checkout went.
  validateSearch: z.object({ tier: text, next: text, subscription: text }),
  loaderDeps: ({ search }) => ({ next: search.next }),
  // Someone with nothing left to set up goes back to the page that sent them here, else
  // to the dashboard. A check that fails is the page's to show, with a retry. This waits
  // on the API, so it is the loader's: the page's own waiting screen shows meanwhile.
  loader: async ({ context, deps }) => {
    const onboarding = await context.queryClient.ensureQueryData(onboardingQuery).catch(() => null);
    if (!onboarding || onboarding.required) return;
    const returnPath = rememberOnboardingReturnPath(deps.next);
    forgetOnboardingReturnPath();
    throw returnPath ? redirect({ href: returnPath, replace: true }) : redirect({ to: "/dashboard", replace: true });
  },
  pendingComponent: AccountOpeningScreen,
  pendingMs: 0,
  pendingMinMs: 0,
  component: OnboardingPage,
  head: () => ({ meta: [{ title: "Get started | Agent Barn" }] }),
});
