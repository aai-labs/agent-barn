"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";
import { CircleCheck, ExternalLink, Lock, Plug } from "lucide-react";

import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { LogoMark } from "@/components/logo-mark";
import { AgentAvatar } from "@/features/agents/components/agent-avatar";
import { useAgent } from "@/features/agents/hooks/use-agent";
import type { Agent } from "@/features/agents/schemas";
import { canAgent } from "@/features/agents/utils";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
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
  // This page exists to take a key, so a new connection starts with one to fill in.
  return {
    ...value,
    name: params.get("name") ?? "",
    baseUrl: params.get("base_url") ?? "",
    isolated: true,
    auth: { type: "bearer" },
  };
}

/** Who asked for this, and the one way from here to the rest of the Agent's integrations. */
function AgentCard({ agent }: { agent: Agent }) {
  const { organizations } = useOrganizationContext();
  const organization = organizations.find((org) => org.id === agent.organizationId);
  return (
    <Link
      href={`/dashboard/${agent.organizationId}/agents/${agent.id}/configuration?section=keys`}
      className="flex items-center gap-3 rounded-xl border p-2.5 no-underline transition-colors hover:bg-[var(--bg-soft)]"
      style={{ borderColor: "var(--line)", color: "var(--ink)" }}
      aria-label={`Open ${agent.name}'s integrations in Agent Barn`}
    >
      <AgentAvatar agent={agent} size="sm" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-semibold">{agent.name}</span>
        {organization && (
          <span className="block truncate text-[13px]" style={{ color: "var(--ink-3)" }}>
            {organization.name}
          </span>
        )}
      </span>
      <span
        className="inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] font-medium"
        style={{ borderColor: "var(--line-strong)", background: "var(--bg-elev)", color: "var(--ink-2)" }}
      >
        <Plug aria-hidden className="size-3.5" />
        Integrations
        <ExternalLink aria-hidden className="size-3" style={{ color: "var(--ink-4)" }} />
      </span>
    </Link>
  );
}

function Notice({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col gap-4">
      <div role="alert" className="flex flex-col gap-2">
        <h1 className="m-0 text-[22px] font-semibold tracking-tight">{title}</h1>
        <p className="m-0" style={{ color: "var(--ink-3)" }}>
          {children}
        </p>
      </div>
      {action}
    </div>
  );
}

/**
 * Where an Agent sends a person to add, or replace the credential of, one of its Custom API
 * connections, so the credential is never typed into a chat. It stands alone, without the
 * dashboard's shell. Isolated only: a running Agent picks the connection up without a restart
 * once it syncs.
 */
export function ConnectionLinkPage({ agentId }: { agentId: string }) {
  const params = useSearchParams();
  const slug = params.get("connection");
  const { user } = useCurrentUser();
  const { agent, isLoading, error } = useAgent(agentId);
  const running = agent?.status === "RUNNING";
  const { connections, isLoadingConnections, connectionMutation } = useCustomApi(agentId, running);
  const existing = slug ? connections?.find((connection) => connection.slug === slug) : undefined;
  const [value, setValue] = useState<CustomApiWrite | null>(null);
  const allowed = canAgent(agent, "agent.update") && canAgent(agent, "agent.secret.manage");

  let body;
  if (isLoading || (allowed && isLoadingConnections)) {
    body = (
      <p role="status" className="m-0" style={{ color: "var(--ink-3)" }}>
        Loading…
      </p>
    );
  } else if (error || !agent || !allowed) {
    body = (
      <Notice
        title={`You don't have permission to add connections to ${agent?.name ?? "this Agent"}`}
        action={
          <Link href="/dashboard" className="af-btn self-start no-underline">
            Go to your dashboard
          </Link>
        }
      >
        Only people who can edit the Agent and manage its secrets in Agent Barn can do this. Ask one of them to open
        this link, or to give you that access.
      </Notice>
    );
  } else if (slug && !existing) {
    body = (
      <Notice title="This link is out of date">
        {agent.name} has no connection called <code className="font-mono">{slug}</code>. Ask {agent.name} for a new
        link.
      </Notice>
    );
  } else if (connectionMutation.isSuccess) {
    body = (
      <div role="status" className="flex flex-col gap-2">
        <CircleCheck aria-hidden className="size-8" style={{ color: "var(--ok)" }} />
        <h1 className="m-0 text-[22px] font-semibold tracking-tight">Saved</h1>
        <p className="m-0" style={{ color: "var(--ink-3)" }}>
          {running
            ? `Go back to your chat and tell ${agent.name} it's saved. It can use the connection without a restart.`
            : `${agent.name} can use the connection when it next starts.`}
        </p>
      </div>
    );
  } else if (existing && running && existing.appliedIsolated !== true) {
    body = (
      <Notice title={`${existing.name} can't be changed here`}>
        {existing.isolated
          ? `${existing.name} is waiting for ${agent.name} to restart before it can be changed here.`
          : `${existing.name} gives ${agent.name} its credential directly, so replacing it here would restart ${agent.name}.`}{" "}
        Change it in {agent.name}&apos;s integrations instead.
      </Notice>
    );
  } else {
    const draft = value ?? initialValue(existing, params);
    const submit = (event: FormEvent) => {
      event.preventDefault();
      const data = connectionPayload(draft);
      connectionMutation.mutate(existing ? { id: existing.id, data, restart: false } : { data });
    };
    body = (
      <form className="flex flex-col gap-5" onSubmit={submit} aria-labelledby="connection-link-heading">
        <div className="flex flex-col gap-1.5">
          <h1 id="connection-link-heading" className="m-0 text-[26px] font-semibold leading-tight tracking-tight">
            {existing
              ? `Replace the ${existing.name} key for ${agent.name}`
              : `Add your ${draft.name.trim() || "API"} key for ${agent.name}`}
          </h1>
          <p className="m-0" style={{ color: "var(--ink-3)" }}>
            {existing ? "Enter the new credential below. " : `${agent.name} filled in the details below; change anything that's wrong. `}
            Never paste the key in chat.
          </p>
        </div>
        <ConnectionForm
          agent={agent}
          connection={existing}
          value={draft}
          onChange={setValue}
          prefix="connection-link"
          isolationLocked
        />
        {connectionMutation.error && (
          <p role="alert" className="m-0 text-sm" style={{ color: "var(--warn)" }}>
            {problem(connectionMutation.error)}
          </p>
        )}
        <button
          type="submit"
          className="af-btn af-btn-primary w-full justify-center rounded-full py-2.5"
          disabled={connectionMutation.isPending}
        >
          {connectionMutation.isPending ? "Saving…" : "Save key"}
        </button>
        <p
          className="m-0 flex gap-2.5 rounded-[10px] px-3.5 py-3 text-[13px]"
          style={{ background: "var(--bg-soft)", color: "var(--ink-3)" }}
        >
          <Lock aria-hidden className="mt-0.5 size-3.5 shrink-0" />
          Stays in Agent Barn. {agent.name} only gets a gateway token, never the key itself.
        </p>
      </form>
    );
  }

  return (
    <div className="flex min-h-svh flex-col" style={{ background: "var(--bg)", color: "var(--ink)" }}>
      <header className="flex items-center gap-2 px-4 py-4 sm:px-8 sm:py-6">
        <LogoMark size={18} />
        <span className="text-sm font-semibold" style={{ color: "var(--ink-2)" }}>
          Agent Barn
        </span>
      </header>
      <main className="flex flex-1 justify-center px-4 pb-8 pt-2 sm:pt-10">
        <div className="flex w-full max-w-[460px] flex-col gap-6">
          {agent && <AgentCard agent={agent} />}
          {body}
        </div>
      </main>
      <footer className="px-4 py-6 text-center text-[13px]" style={{ color: "var(--ink-4)" }}>
        Signed in as {user.email}
      </footer>
    </div>
  );
}
