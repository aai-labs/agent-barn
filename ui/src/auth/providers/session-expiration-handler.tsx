"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { loginPathReturningTo } from "@/auth/return-path";

export function SessionExpirationHandler() {
  const router = useRouter();
  const queryClient = useQueryClient();

  useEffect(() => {
    queryClient.clear();
    router.replace(loginPathReturningTo(`${window.location.pathname}${window.location.search}`));
  }, [queryClient, router]);

  return <AuthLoadingFallback message="Your session ended. Taking you to log in…" />;
}

