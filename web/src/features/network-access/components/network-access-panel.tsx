import { useState } from "react";
import { Globe, Loader2, RotateCcw } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { SettingsSection } from "@/components/settings/settings-section";
import { SettingsSwitch } from "@/components/settings/settings-switch";
import { agentLink } from "@/features/agents/links";
import { Link } from "@/shared/link";
import { toastError } from "@/shared/toast";

import { useNetworkAccess, useUpdateNetworkAccess } from "../hooks/use-network-access";
import { useRestartAgents } from "../hooks/use-restart-agents";
import type { NetworkAccess, NetworkAccessMode } from "../schemas";
import { NetworkDestinationsSection } from "./network-destinations-section";

const WHAT_IT_DOES =
  "Watch records which sites your Agents connect to, when and how often. It never records page addresses, searches or content.";
const LIMITS = [
  "Public sites are not blocked. Connections to private network addresses are refused.",
  "Programs that ignore proxy settings still connect, but aren't listed.",
  "Agents reach the internet through Agent Barn's proxy, so if the proxy is down, their web access and chat apps stop until it is back.",
];
const TOGGLE_LABEL_ID = "network-access-watch-toggle-label";

export function NetworkAccessPanel({ organizationId }: { organizationId: string }) {
  const { networkAccess, isLoading, error, refetch } = useNetworkAccess();
  const update = useUpdateNetworkAccess();
  const [confirming, setConfirming] = useState(false);
  // Kept while the dialog closes, so its text does not change once the mode has.
  const [target, setTarget] = useState<NetworkAccessMode>("WATCH");

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
        <Loader2 size={15} className="animate-spin" /> Loading network access…
      </div>
    );
  }
  if (error || !networkAccess) {
    return <AppErrorState error={error} title="We couldn't load network access" onRetry={() => void refetch()} />;
  }

  const watching = networkAccess.mode === "WATCH";
  const turningOn = target === "WATCH";

  return (
    <div className="flex flex-col gap-5">
      <SettingsSection title="Watch" description={WHAT_IT_DOES}>
        <div className="flex flex-col gap-4">
          <p className="m-0 max-w-2xl text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
            {WHAT_IT_DOES}
          </p>
          <ul className="m-0 max-w-2xl list-disc space-y-1 pl-5 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            {LIMITS.map((limit) => (
              <li key={limit}>{limit}</li>
            ))}
          </ul>
          <SettingsSwitch
            labelId={TOGGLE_LABEL_ID}
            label="Watch where Agents connect"
            checked={watching}
            disabled={update.isPending || !networkAccess.canManage}
            onChange={(checked) => {
              setTarget(checked ? "WATCH" : "OFF");
              setConfirming(true);
            }}
          />
          <AgentsToRestart key={organizationId} organizationId={organizationId} networkAccess={networkAccess} />
        </div>
      </SettingsSection>

      <NetworkDestinationsSection organizationId={organizationId} watching={watching} />

      <ConfirmationDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={turningOn ? "Turn Watch on?" : "Turn Watch off?"}
        description={
          turningOn
            ? "Each Agent connects through the proxy from its next restart. Running Agents aren't restarted for you."
            : "Each Agent connects directly again from its next restart. What was recorded is kept."
        }
        confirmLabel={turningOn ? "Turn on" : "Turn off"}
        pendingLabel="Saving…"
        icon={<Globe size={18} />}
        isPending={update.isPending}
        onConfirm={() =>
          update.mutate(target, {
            onError: (failure) => toastError(failure, "Network access wasn't changed. Try again."),
            onSettled: () => setConfirming(false),
          })
        }
      />
    </div>
  );
}

function AgentsToRestart({ organizationId, networkAccess }: { organizationId: string; networkAccess: NetworkAccess }) {
  const { restartAll, progress, failed } = useRestartAgents(organizationId);
  const [confirming, setConfirming] = useState(false);
  const agents = networkAccess.agentsToRestart;
  if (agents.length === 0 && !progress && failed.length === 0) return null;

  return (
    <section
      aria-label="Agents to restart"
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3 text-[0.84rem]"
      style={{ background: "var(--warn-soft)", color: "var(--ink-2)" }}
    >
      <div className="flex min-w-0 flex-col gap-3">
        {agents.length > 0 && (
          <AgentNames
            organizationId={organizationId}
            title={
              networkAccess.mode === "WATCH"
                ? "Restart these Agents to start watching them"
                : "Restart these Agents to stop watching them"
            }
            agents={agents}
          />
        )}
        {failed.length > 0 && (
          <AgentNames
            organizationId={organizationId}
            title="These Agents couldn't be restarted. Open each one to check it."
            agents={failed}
          />
        )}
      </div>
      {networkAccess.canManage && (progress || agents.length > 0) && (
        <button type="button" className="af-btn" disabled={progress !== null} onClick={() => setConfirming(true)}>
          <RotateCcw size={14} className={progress ? "animate-spin [animation-direction:reverse]" : undefined} />
          {progress ? `Restarting ${progress.done} of ${progress.total}…` : "Restart all"}
        </button>
      )}
      <ConfirmationDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={agents.length === 1 ? "Restart 1 Agent?" : `Restart ${agents.length} Agents?`}
        description="Anything these Agents are doing now is interrupted. Keep this page open until they have restarted."
        confirmLabel="Restart all"
        icon={<RotateCcw size={18} />}
        onConfirm={() => {
          setConfirming(false);
          void restartAll(agents);
        }}
      />
    </section>
  );
}

function AgentNames({
  organizationId,
  title,
  agents,
}: {
  organizationId: string;
  title: string;
  agents: NetworkAccess["agentsToRestart"];
}) {
  return (
    <div>
      <p className="m-0 font-medium" style={{ color: "var(--ink)" }}>
        {title}
      </p>
      <ul className="m-0 mt-1 flex list-none flex-wrap gap-x-4 gap-y-1 p-0">
        {agents.map((agent) => (
          <li key={agent.id}>
            <Link {...agentLink(organizationId, agent.id)} className="underline underline-offset-4">
              {agent.name}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
