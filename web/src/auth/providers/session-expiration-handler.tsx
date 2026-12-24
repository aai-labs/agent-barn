import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { loginSearchReturningTo, rememberReturnFragment } from "@/auth/return-path";
import { useNavigate } from "@tanstack/react-router";

export function SessionExpirationHandler() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  useEffect(() => {
    queryClient.clear();
    const path = `${window.location.pathname}${window.location.search}`;
    rememberReturnFragment(path, window.location.hash.slice(1));
    void navigate({ to: "/login", search: loginSearchReturningTo(path), replace: true });
  }, [queryClient, navigate]);

  return <AuthLoadingFallback message="Your session ended. Taking you to log in…" />;
}
