import { createFileRoute } from "@tanstack/react-router";
import { Suspense } from "react";

import { SetPasswordForm } from "@/auth/components/set-password-form";

function SetPasswordPage() {
  return (
    <Suspense fallback={null}>
      <SetPasswordForm />
    </Suspense>
  );
}

export const Route = createFileRoute("/_auth/set-password/")({
  component: SetPasswordPage,
});
