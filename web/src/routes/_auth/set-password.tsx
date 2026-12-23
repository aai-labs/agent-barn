import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";

import { text } from "@/shared/search";
import { SetPasswordForm } from "@/auth/components/set-password-form";

function SetPasswordPage() {
  const { token } = Route.useSearch();
  return <SetPasswordForm token={token ?? ""} />;
}

export const Route = createFileRoute("/_auth/set-password")({
  validateSearch: z.object({ token: text }),
  component: SetPasswordPage,
});
