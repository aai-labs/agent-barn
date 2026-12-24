import { createFileRoute } from "@tanstack/react-router";
import { AccountPage } from "@/features/account/components/account-page";

function AccountRoute() {
  return <AccountPage />;
}

export const Route = createFileRoute("/_app/dashboard/account")({
  component: AccountRoute,
});
