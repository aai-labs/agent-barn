import { createFileRoute } from "@tanstack/react-router";
import { LoginForm } from "@/auth/components/login-form";
import { firstValue } from "@/auth/return-path";

function LoginPage() {
  const { error, next } = Route.useSearch() as Record<string, string | string[] | undefined>;
  return <LoginForm signInError={firstValue(error)} origin="login" returnPath={firstValue(next)} />;
}

export const Route = createFileRoute("/_auth/login/")({
  component: LoginPage,
});
