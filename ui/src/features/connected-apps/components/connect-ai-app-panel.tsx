"use client";

import { useQuery } from "@tanstack/react-query";

import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";
import { mcpEndpointKey } from "@/shared/query-keys";

import { McpEndpointSchema, type McpEndpoint } from "../schemas";

/** The selected Organization's Agent Barn MCP Endpoint and how each kind of AI app connects to it. */
export function ConnectAiAppPanel() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id;
  const { data: endpoint, error } = useQuery({
    queryKey: mcpEndpointKey.detail(organizationId ?? ""),
    queryFn: async () =>
      (
        await api.get<McpEndpoint>(`/api/v1/organizations/${organizationId}/mcp-endpoint`, {
          schema: McpEndpointSchema,
        })
      ).data,
    enabled: !!organizationId,
    retry: false,
  });

  if (!selectedOrganization) return null;

  return (
    <section className="af-card p-6">
      <h2 className="mb-1 text-[15px] font-semibold">Connect an AI app</h2>
      <p className="mb-4 text-[13.5px]" style={{ color: "var(--ink-3)" }}>
        Work with {selectedOrganization.name}&apos;s Agents from Claude and other MCP apps. Switch Organization to
        get another one&apos;s URL.
      </p>
      {error && (
        <p role="alert" className="mb-3 text-sm">
          Could not load the MCP URL.
        </p>
      )}
      {endpoint && (
        <div className="mb-5 flex flex-wrap items-center gap-2">
          <code className="break-all rounded-lg px-3 py-2 text-sm" style={{ background: "var(--bg-soft)" }}>
            {endpoint.url}
          </code>
          <button
            type="button"
            className="af-btn af-btn-sm"
            onClick={() => void navigator.clipboard.writeText(endpoint.url)}
          >
            Copy URL
          </button>
        </div>
      )}
      <dl className="grid gap-3 text-[13px]" style={{ color: "var(--ink-2)" }}>
        <div>
          <dt className="font-medium">Claude.ai and Claude Desktop</dt>
          <dd>
            Add a custom connector with this URL and connect it. Agent Barn opens so you can log in and approve it.
            In a Claude Team or Enterprise workspace, add the connector without an API key so each member signs in
            as themselves.
          </dd>
        </div>
        <div>
          <dt className="font-medium">Claude Code</dt>
          <dd>
            Run <code className="break-all">claude mcp add --transport http agentbarn {endpoint?.url ?? "<URL>"}</code>, then{" "}
            <code>/mcp</code> to sign in.
          </dd>
        </div>
        <div>
          <dt className="font-medium">Cursor, Codex, VS Code and other tools you set up yourself</dt>
          <dd>
            Add the URL as a remote MCP server. If the tool can&apos;t sign in, send one of your personal API keys
            as <code>Authorization: Bearer abk_…</code>. Never put a personal API key in a connector others share:
            everyone using it would act as you.
          </dd>
        </div>
      </dl>
    </section>
  );
}
