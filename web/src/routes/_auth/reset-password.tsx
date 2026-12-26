import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";

import { text } from "@/shared/search";
import { ResetPasswordForm } from "@/auth/components/reset-password-form";

function ResetPasswordPage() {
  const { token } = Route.useSearch();
  return <ResetPasswordForm token={token ?? ""} />;
}

export const Route = createFileRoute("/_auth/reset-password")({
  validateSearch: z.object({ token: text }),
  component: ResetPasswordPage,
});
