"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { loginPathReturningTo, rememberReturnFragment } from "@/auth/return-path";

export function SessionExpirationHandler() {
  const router = useRouter();
  const queryClient = useQueryClient();

  useEffect(() => {
    queryClient.clear();
    const path = `${window.location.pathname}${window.location.search}`;
    rememberReturnFragment(path, window.location.hash.slice(1));
    router.replace(loginPathReturningTo(path));
  }, [queryClient, router]);

  return <AuthLoadingFallback message="Your session ended. Taking you to log in…" />;
}

