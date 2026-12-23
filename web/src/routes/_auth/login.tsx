import { createFileRoute } from "@tanstack/react-router";
import { LoginForm } from "@/auth/components/login-form";
import { z } from "zod";
import { text } from "@/shared/search";

function LoginPage() {
  const { error, next } = Route.useSearch();
  return <LoginForm signInError={error} origin="login" returnPath={next} />;
}

export const Route = createFileRoute("/_auth/login")({
  // `method=email` opens the email form; the form reads it itself.
  validateSearch: z.object({ error: text, next: text, method: text }),
  component: LoginPage,
});
