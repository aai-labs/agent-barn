import { Metadata } from "next";

import { LoginForm } from "@/auth/components/login-form";
import { firstValue } from "@/auth/return-path";

export const metadata: Metadata = { title: "Sign up | Agent Barn" };

export default async function SignupPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[]; tier?: string | string[]; next?: string | string[] }>;
}) {
  const { error, tier, next } = await searchParams;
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
