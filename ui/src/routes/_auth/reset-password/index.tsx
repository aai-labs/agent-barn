import { createFileRoute } from "@tanstack/react-router";
import { Suspense } from "react";

import { ResetPasswordForm } from "@/auth/components/reset-password-form";

function ResetPasswordPage() {
  return (
    <Suspense fallback={null}>
      <ResetPasswordForm />
    </Suspense>
  );
}

export const Route = createFileRoute("/_auth/reset-password/")({
  component: ResetPasswordPage,
});
