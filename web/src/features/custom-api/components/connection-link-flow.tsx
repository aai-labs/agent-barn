import { Link } from "@/shared/navigation";
import { useId, useState, type FormEvent, type ReactNode } from "react";
import { CircleCheck, Lock } from "lucide-react";

import { useAgent } from "@/features/agents/hooks/use-agent";
import { canAgent } from "@/features/agents/utils";
import { ApiError } from "@/shared/api/error/errors";

import { useCustomApi } from "../hooks/use-custom-api";
import type { CustomApiConnection, CustomApiWrite } from "../schemas";
import { connectionDraft, connectionPayload } from "./connection-drafts";
import { ConnectionForm } from "./connection-form";

/** What an Agent's connection link asks for: a new connection, or a new key for `connection`. */
export type ConnectionLinkTarget = {
  /** The existing connection's identifier whose key is replaced. */
  connection: string | null;
  name: string | null;
  baseUrl: string | null;
};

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

/** The draft: always isolated, with what the Agent's link filled in for a new one. */
function initialValue(existing: CustomApiConnection | undefined, target: ConnectionLinkTarget): CustomApiWrite {
  const { value } = connectionDraft(existing);
  if (existing) return { ...value, isolated: true };
  // This page exists to take a key, so a new connection starts with one to fill in.
  return {
    ...value,
    name: target.name ?? "",
    baseUrl: target.baseUrl ?? "",
    isolated: true,
    auth: { type: "bearer" },
  };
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
 * Adding, or replacing the credential of, one of an Agent's Custom API connections from the link
 * the Agent sent, so the credential is never typed into a chat. Shown on the stand-alone connect
 * page and in a dialog over Web Chat (`inChat`). Isolated only: a running Agent picks the
 * connection up without a restart once it syncs. Permissions are checked here, not by the link.
 */
export function ConnectionLinkFlow({
  agentId,
  target,
  inChat = false,
}: {
  agentId: string;
  target: ConnectionLinkTarget;
  inChat?: boolean;
}) {
  const slug = target.connection;
  const headingId = useId();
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
          inChat ? undefined : (
            <Link href="/dashboard" className="af-btn self-start no-underline">
              Go to your dashboard
            </Link>
          )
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
            ? `${inChat ? "Close this and tell" : "Go back to your chat and tell"} ${agent.name} it's saved. It can use the connection without a restart.`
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
    const draft = value ?? initialValue(existing, target);
    const submit = (event: FormEvent) => {
      event.preventDefault();
      const data = connectionPayload(draft);
      connectionMutation.mutate(existing ? { id: existing.id, data, restart: false } : { data });
    };
    body = (
      <form className="flex flex-col gap-5" onSubmit={submit} aria-labelledby={headingId}>
        <div className="flex flex-col gap-1.5">
          <h1 id={headingId} className="m-0 text-[26px] font-semibold leading-tight tracking-tight">
            {existing
              ? `Replace the ${existing.name} key for ${agent.name}`
              : `Add your ${draft.name.trim() || "API"} key for ${agent.name}`}
          </h1>
          <p className="m-0" style={{ color: "var(--ink-3)" }}>
            {existing
              ? "Enter the new credential below. "
              : `${agent.name} filled in the details below; change anything that's wrong. `}
            Never paste the key in chat.
          </p>
        </div>
        <ConnectionForm
          agent={agent}
          connection={existing}
          value={draft}
          onChange={setValue}
          prefix={inChat ? "connection-link-chat" : "connection-link"}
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

  return body;
}
