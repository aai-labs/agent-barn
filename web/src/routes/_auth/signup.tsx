import { createFileRoute } from "@tanstack/react-router";

import { LoginForm } from "@/auth/components/login-form";
import { z } from "zod";
import { text } from "@/shared/search";

function SignupPage() {
  const { error, tier, next } = Route.useSearch();
  // The tier chosen on the pricing page, carried through Google to onboarding.
  return <LoginForm signInError={error} origin="signup" tierKey={tier} returnPath={next} />;
}

export const Route = createFileRoute("/_auth/signup")({
  validateSearch: z.object({ error: text, tier: text, next: text }),
  component: SignupPage,
  head: () => ({ meta: [{ title: "Sign up | Agent Barn" }] }),
});
