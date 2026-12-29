import { useEffect } from "react";
import { createFileRoute, Outlet } from "@tanstack/react-router";

import { useLogout } from "@/auth/hooks/use-logout";

/** The signed-out pages: arriving on one ends whatever session the tab still holds. */
function AuthLayout() {
  const { logout } = useLogout();

  useEffect(() => {
    void logout();
  }, [logout]);

  return <Outlet />;
}

export const Route = createFileRoute("/_auth")({
  component: AuthLayout,
});
