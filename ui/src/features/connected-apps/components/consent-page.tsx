"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { ApiError } from "@/shared/api/error/errors";
import { connectedAppRequestsKey } from "@/shared/query-keys";

import {
  AuthorizationDecisionSchema,
  AuthorizationRequestSchema,
  type AccessMode,
  type AuthorizationDecision,
  type AuthorizationRequest,
} from "../schemas";

const url = "/api/v1/oauth/authorization-requests";

const ACCESS_CHOICES: { mode: AccessMode; label: string; description: string }[] = [
  {
    mode: "FULL",
    label: "Full access",
    description: "Read and chat with your Agents, start, stop and change them, and run Workflows.",
  },
  {
    mode: "READ_ONLY",
    label: "Read-only",
    description: "See your Agents, their chats, tasks and Workflow runs. It cannot change anything.",
  },
];

function hostOf(clientId: string) {
  try {
    return new URL(clientId).host;
  } catch {
    return clientId;
  }
}

/** Where a person approves or denies an AI app's request to act for them in one Organization. */
export function ConsentPage({ requestId }: { requestId: string | null }) {
  const { data: request, error, isPending } = useQuery({
    queryKey: connectedAppRequestsKey.detail(requestId ?? ""),
    queryFn: async () =>
      (await api.get<AuthorizationRequest>(`${url}/${requestId}`, { schema: AuthorizationRequestSchema })).data,
    enabled: !!requestId,
    retry: false,
  });

  return (
    <main className="grid min-h-screen place-items-center p-6" style={{ background: "var(--bg)" }}>
      <section className="af-card w-full max-w-md p-6">
        {!requestId || error ? (
          <ClosedRequest error={error} />
        ) : isPending || !request ? (
          <p className="text-[13.5px]" style={{ color: "var(--ink-3)" }}>
            Loading the app&apos;s request…
          </p>
        ) : (
          <ConsentForm request={request} />
        )}
      </section>
    </main>
  );
}

function ClosedRequest({ error }: { error: unknown }) {
  const forbidden = error instanceof ApiError && error.status === 403;
  return (
    <>
      <h1 className="mb-2 text-[17px] font-semibold">
        {forbidden ? "You can't connect this app here" : "This connection request is no longer open"}
      </h1>
      <p className="text-[13.5px]" style={{ color: "var(--ink-3)" }}>
        {forbidden && error instanceof Error
          ? error.message
          : "It expired or was already answered. Go back to the app and connect again."}
      </p>
    </>
  );
}

function ConsentForm({ request }: { request: AuthorizationRequest }) {
  const readOnlyRequested = request.requestedAccessMode === "READ_ONLY";
  const [mode, setMode] = useState<AccessMode>(request.requestedAccessMode);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const appName = request.clientName || "An app";

  async function answer(decision: "approve" | "deny") {
    setBusy(true);
    setMessage(null);
    try {
      const result = await api.post<AuthorizationDecision>(
        `${url}/${request.id}/${decision}`,
        decision === "approve" ? { accessMode: mode } : undefined,
        { schema: AuthorizationDecisionSchema },
      );
      window.location.assign(result.data.redirectUrl);
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Could not answer the app");
      setBusy(false);
    }
  }

  return (
    <>
      <h1 className="mb-1 text-[17px] font-semibold">Connect {appName} to Agent Barn</h1>
      <p className="mb-4 text-[13.5px]" style={{ color: "var(--ink-3)" }}>
        {appName} wants to act as you in <strong>{request.organizationName}</strong>, with your own permissions
        on its Agents.
      </p>

      <dl className="mb-4 grid gap-1 text-[13px]" style={{ color: "var(--ink-2)" }}>
        <dt className="font-medium">App</dt>
        <dd className="mb-2">
          {request.clientIdIsUrl
            ? `Published at ${hostOf(request.clientId)}`
            : "Agent Barn has not verified this app's name."}
        </dd>
        <dt className="font-medium">Returns to</dt>
        <dd>{request.redirectOrigin}</dd>
      </dl>

      {request.loopbackOnly && (
        <p className="mb-4 rounded-lg p-3 text-[13px]" style={{ background: "var(--bg-soft)" }}>
          This app receives your answer on your own computer. Only continue if you just started connecting it.
        </p>
      )}

      <fieldset className="mb-5 grid gap-2" disabled={busy}>
        <legend className="mb-2 text-[13px] font-medium">Access</legend>
        {ACCESS_CHOICES.map((choice) => {
          const unavailable = choice.mode === "FULL" && readOnlyRequested;
          return (
            <label
              key={choice.mode}
              className="flex cursor-pointer items-start gap-2 text-[13px]"
              style={{ opacity: unavailable ? 0.5 : 1 }}
            >
              <input
                type="radio"
                name="access"
                value={choice.mode}
                checked={mode === choice.mode}
                disabled={unavailable}
                onChange={() => setMode(choice.mode)}
                className="mt-1"
              />
              <span>
                <span className="font-medium">{choice.label}</span>
                <span className="block" style={{ color: "var(--ink-3)" }}>
                  {choice.description}
                </span>
              </span>
            </label>
          );
        })}
      </fieldset>

      {message && (
        <p role="alert" className="mb-3 text-[13px]" style={{ color: "var(--danger)" }}>
          {message}
        </p>
      )}

      <div className="flex justify-end gap-2">
        <button type="button" className="af-btn" disabled={busy} onClick={() => void answer("deny")}>
          Deny
        </button>
        <button type="button" className="af-btn af-btn-primary" disabled={busy} onClick={() => void answer("approve")}>
          Allow
        </button>
      </div>
    </>
  );
}
