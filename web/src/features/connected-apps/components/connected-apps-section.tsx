import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { api } from "@/shared/api";
import { connectedAppsKey } from "@/shared/query-keys";

import { ConnectedAppListSchema, type ConnectedApp } from "../schemas";

const url = "/api/v1/auth/me/connected-apps";

function appName(connectedApp: ConnectedApp) {
  return connectedApp.clientName || "Unnamed app";
}

/** AI apps the person approved through OAuth that can still act for them, with a way to disconnect each. */
export function ConnectedAppsSection() {
  const queryClient = useQueryClient();
  const {
    data: apps = [],
    isPending,
    error,
    refetch,
  } = useQuery({
    queryKey: connectedAppsKey.lists(),
    queryFn: async () => (await api.get<ConnectedApp[]>(url, { schema: ConnectedAppListSchema })).data,
    retry: false,
  });
  const [revoke, setRevoke] = useState<ConnectedApp | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function revokeApp() {
    if (!revoke) return;
    setBusy(true);
    setMessage(null);
    try {
      await api.delete(`${url}/${revoke.id}`);
      setRevoke(null);
      void queryClient.invalidateQueries({ queryKey: connectedAppsKey.all });
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Could not disconnect the app");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="af-card p-6">
      <h2 className="mb-1 text-[15px] font-semibold">Connected apps</h2>
      <p className="mb-5 text-[13.5px]" style={{ color: "var(--ink-3)" }}>
        AI apps you signed in to Agent Barn. Each acts as you in one Organization, with the access you chose. To connect
        another, open that Organization&apos;s Settings → AI apps.
      </p>
      {message && (
        <p role="alert" className="mb-3 text-sm" style={{ color: "var(--err)" }}>
          {message}
        </p>
      )}
      {error && (
        <div role="alert" className="mb-3 text-sm">
          Could not load connected apps.{" "}
          <button type="button" className="af-btn af-btn-sm" onClick={() => void refetch()}>
            Retry
          </button>
        </div>
      )}
      {isPending && !error && <p className="text-sm">Loading connected apps…</p>}
      {!isPending &&
        !error &&
        (apps.length === 0 ? (
          <p className="text-sm">No connected apps.</p>
        ) : (
          <ul className="divide-y" style={{ borderColor: "var(--line)" }}>
            {apps.map((connectedApp) => (
              <li key={connectedApp.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div>
                  <div className="text-sm font-medium">{appName(connectedApp)}</div>
                  <div className="text-xs" style={{ color: "var(--ink-3)" }}>
                    {connectedApp.organizationName} · {connectedApp.accessMode === "FULL" ? "Full access" : "Read only"}{" "}
                    · Connected {new Date(connectedApp.createdAt).toLocaleDateString()} · Last used{" "}
                    {connectedApp.lastUsedAt ? new Date(connectedApp.lastUsedAt).toLocaleDateString() : "never"}
                  </div>
                </div>
                <button type="button" className="af-btn af-btn-sm" onClick={() => setRevoke(connectedApp)}>
                  Disconnect
                </button>
              </li>
            ))}
          </ul>
        ))}
      <ConfirmationDialog
        open={!!revoke}
        onOpenChange={(open) => {
          if (!open) setRevoke(null);
        }}
        title="Disconnect app"
        description={`Disconnect ${revoke ? appName(revoke) : "this app"}? It loses access at once and has to be connected again.`}
        confirmLabel="Disconnect"
        onConfirm={revokeApp}
        isPending={busy}
        variant="destructive"
      />
    </section>
  );
}
