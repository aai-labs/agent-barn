import { createFileRoute } from "@tanstack/react-router";

import { LoginForm } from "@/auth/components/login-form";
import { firstValue } from "@/auth/return-path";

function SignupPage() {
  const { error, tier, next } = Route.useSearch() as Record<string, string | string[] | undefined>;
  // The tier chosen on the pricing page, carried through Google to onboarding.
  return (
    <LoginForm
      signInError={firstValue(error)}
      origin="signup"
      tierKey={firstValue(tier)}
      returnPath={firstValue(next)}
    />
  );
}

export const Route = createFileRoute("/_auth/signup/")({
  component: SignupPage,
  head: () => ({ meta: [{ title: "Sign up | Agent Barn" }] }),
});
