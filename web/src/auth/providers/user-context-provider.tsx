import { createContext, type ReactNode, useContext, useEffect } from "react";
import type { QueryObserverResult } from "@tanstack/react-query";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { AppErrorState } from "@/components/app-error-state";
import { ApiError } from "@/shared/api/error/errors";
import { isServerUnavailable } from "@/shared/api/error/server-unavailable";
import { ApiResult } from "@/shared/api/types";

import type { CurrentUserContext } from "../schemas";
import { useCurrentUserContext } from "../hooks/use-current-user-context";
import { useAuthStore } from "./auth-store";

type UserContextType = {
  userContext: CurrentUserContext;
  user: CurrentUserContext;
  refetch: () => Promise<QueryObserverResult<ApiResult<CurrentUserContext>, Error>>;
};

const CurrentUserContextState = createContext<UserContextType | undefined>(undefined);

// Not "your session is valid": during an outage the session was only kept, because no
// server answered to say otherwise.
const unreachableCopy = {
  title: "Can't reach Agent Barn",
  description: "The server isn't responding right now. You're still signed in. Try again in a moment.",
  retryLabel: "Try again",
};

const accountErrorCopy = {
  title: "We couldn't load your account",
  description: "Your account details are unavailable right now.",
  retryLabel: "Retry account",
};

/** The full-page screen for an account that could not be read, with a retry. */
export function AccountLoadError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const copy = error instanceof ApiError && isServerUnavailable(error.status) ? unreachableCopy : accountErrorCopy;
  return (
    <AppErrorState
      error={error}
      title={copy.title}
      description={copy.description}
      retryLabel={copy.retryLabel}
      onRetry={onRetry}
      className="min-h-svh"
    />
  );
}

export function UserContextProvider({ children }: { children: ReactNode }) {
  const expireSession = useAuthStore((state) => state.expireSession);
  const { data, isPending, isError, error, refetch } = useCurrentUserContext();
  const userContext = data?.data ?? null;

  const status = (error as { status?: number } | null)?.status ?? null;
  const shouldRedirectToLogin = status === 401;

  useEffect(() => {
    if (shouldRedirectToLogin) {
      expireSession();
    }
  }, [expireSession, shouldRedirectToLogin]);

  if (isPending || shouldRedirectToLogin) {
    return <AuthLoadingFallback message="Loading your account…" />;
  }

  if (isError || !userContext) return <AccountLoadError error={error} onRetry={() => void refetch()} />;

  return (
    <CurrentUserContextState.Provider
      value={{
        userContext,
        user: userContext,
        refetch,
      }}
    >
      {children}
    </CurrentUserContextState.Provider>
  );
}

export function useCurrentUser() {
  const context = useContext(CurrentUserContextState);
  if (!context) {
    throw new Error("useCurrentUser must be used inside UserContextProvider");
  }
  return context;
}
