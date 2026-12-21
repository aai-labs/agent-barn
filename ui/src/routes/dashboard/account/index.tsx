import { createFileRoute } from "@tanstack/react-router";
import { AccountPage } from "@/features/account/components/account-page";

function AccountRoute() {
  return <AccountPage />;
}

export const Route = createFileRoute("/dashboard/account/")({
  component: AccountRoute,
});
