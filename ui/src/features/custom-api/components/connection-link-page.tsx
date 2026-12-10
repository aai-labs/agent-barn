"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { useAgent } from "@/features/agents/hooks/use-agent";
import { canAgent } from "@/features/agents/utils";
import { ApiError } from "@/shared/api/error/errors";

import { useCustomApi } from "../hooks/use-custom-api";
import type { CustomApiConnection, CustomApiWrite } from "../schemas";
import { connectionDraft, connectionPayload } from "./connection-drafts";
import { ConnectionForm } from "./connection-form";

function problem(cause: unknown): string {
  if (cause instanceof ApiError && cause.status === 403) {
    return "You don't have permission to change this Agent's connections. Ask someone who can edit the Agent.";
  }
  if (cause instanceof ApiError && cause.status === 409 && cause.message) return cause.message;
  if (cause instanceof ApiError && cause.status === 422) {
    return cause.message || "Check the base URL and the credentials, then save again.";
  }
  return "Agent Barn could not save the connection just now. Try again in a moment.";
}

/** The draft for this page: always isolated, with what the Agent's link filled in for a new one. */
function initialValue(existing: CustomApiConnection | undefined, params: URLSearchParams): CustomApiWrite {
  const { value } = connectionDraft(existing);
  if (existing) return { ...value, isolated: true };
  return { ...value, name: params.get("name") ?? "", baseUrl: params.get("base_url") ?? "", isolated: true };
}

/**
 * Where an Agent sends a person to add, or replace the credential of, one of its Custom API
 * connections, so the credential is never typed into a chat. Isolated only: a running Agent
 * picks the connection up without a restart once it syncs.
 */
export function ConnectionLinkPage({ agentId }: { agentId: string }) {
  const params = useSearchParams();
  const slug = params.get("connection");
  const { agent, isLoading, error } = useAgent(agentId);
  const running = agent?.status === "RUNNING";
  const { connections, isLoadingConnections, connectionMutation } = useCustomApi(agentId, running);
  const existing = slug ? connections?.find((connection) => connection.slug === slug) : undefined;
  const [value, setValue] = useState<CustomApiWrite | null>(null);
  const allowed = canAgent(agent, "agent.update") && canAgent(agent, "agent.secret.manage");

  let body;
  if (isLoading || (allowed && isLoadingConnections)) {
    body = <p role="status">Loading…</p>;
  } else if (error || !agent || !allowed) {
    body = (
      <p role="alert">
        You can&apos;t add connections to this Agent. Only people who can edit the Agent and manage its secrets in
        Agent Barn can do this. Ask one of them to open this link, or to give you that access.
      </p>
    );
  } else if (slug && !existing) {
    body = (
      <p role="alert">
        This Agent has no connection called <code className="font-mono">{slug}</code>. Ask the Agent for a new
        link.
      </p>
    );
  } else if (connectionMutation.isSuccess) {
    body = (
      <>
        <p role="status" className="font-medium" style={{ color: "var(--ok, var(--ink))" }}>
          Saved.
        </p>
        <p>
          {running
            ? "Go back to your chat and tell the Agent it's saved. It can use the connection without a restart."
            : "The Agent can use the connection when it next starts."}
        </p>
      </>
    );
  } else if (existing && running && existing.appliedIsolated !== true) {
    body = (
      <p role="alert">
        {existing.isolated
          ? `${existing.name} is waiting for this Agent to restart before it can be changed here.`
          : `${existing.name} gives this Agent its credential directly, so replacing it here would restart the Agent.`}{" "}
        Change it in this Agent&apos;s integrations instead.
      </p>
    );
  } else {
    const draft = value ?? initialValue(existing, params);
    const submit = (event: FormEvent) => {
      event.preventDefault();
      const data = connectionPayload(draft);
      connectionMutation.mutate(existing ? { id: existing.id, data, restart: false } : { data });
    };
    body = (
      <form className="flex flex-col gap-4" onSubmit={submit}>
        <p className="text-sm" style={{ color: "var(--ink-3)" }}>
          {existing
            ? `Enter the new credential for ${existing.name}. `
            : `Add an API ${agent.name} can use. `}
          Enter credentials here only, never in a chat.
        </p>
        <ConnectionForm
          agent={agent}
          connection={existing}
          value={draft}
          onChange={setValue}
          prefix="connection-link"
          isolationLocked
        />
        {connectionMutation.error && <p role="alert">{problem(connectionMutation.error)}</p>}
        <div className="flex flex-wrap gap-2">
          <button type="submit" className="af-btn af-btn-primary" disabled={connectionMutation.isPending}>
            {connectionMutation.isPending ? "Saving…" : "Save"}
          </button>
        </div>
      </form>
    );
  }

  return (
    <div className="mx-auto max-w-xl">
      <section className="af-card flex flex-col gap-4 p-6" aria-labelledby="connection-link-heading">
        <h1 id="connection-link-heading" className="m-0 text-[22px] font-semibold tracking-tight">
          {existing ? "Update an API connection" : "Connect an API"}
          {agent ? ` for ${agent.name}` : ""}
        </h1>
        {body}
        {agent && (
          <Link className="text-sm underline" href={`/dashboard/${agent.organizationId}/agents/${agentId}/configuration?section=keys`}>
            All of this Agent&apos;s integrations
          </Link>
        )}
      </section>
    </div>
  );
}
