import { createFileRoute } from "@tanstack/react-router";
import { ForgotPasswordForm } from "@/auth/components/forgot-password-form";

function ForgotPasswordPage() {
  return <ForgotPasswordForm />;
}

export const Route = createFileRoute("/_auth/forgot-password/")({
  component: ForgotPasswordPage,
});
