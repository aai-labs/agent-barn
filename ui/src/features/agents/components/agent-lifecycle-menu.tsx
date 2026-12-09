"use client";

import { RotateCcw } from "lucide-react";

import { ChevronDownIcon, PauseIcon, PlayIcon } from "@/components/icons";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { toastError } from "@/shared/toast";

import { useRestartAgent } from "../hooks/use-restart-agent";
import { useStartAgent } from "../hooks/use-start-agent";
import { useStopAgent } from "../hooks/use-stop-agent";
import type { Agent } from "../schemas";
import { volumeHeld } from "../utils";

const SEAM_LEFT = { borderTopRightRadius: 0, borderBottomRightRadius: 0, borderRightWidth: 0 };
const SEAM_RIGHT = { borderTopLeftRadius: 0, borderBottomLeftRadius: 0, paddingLeft: 10, paddingRight: 10 };

export function AgentLifecycleMenu({ agent }: { agent: Agent }) {
  const startAgent = useStartAgent();
  const stopAgent = useStopAgent();
  const restartAgent = useRestartAgent();

  // The server refuses lifecycle actions while a managed update runs or the Agent's files move.
  const busy = startAgent.isPending || stopAgent.isPending || restartAgent.isPending || volumeHeld(agent);

  const start = () => void startAgent.mutateAsync(agent.id).catch(toastError);
  const pause = () => void stopAgent.mutateAsync(agent.id).catch(toastError);
  const restart = () => void restartAgent.restart(agent.id).catch(toastError);

  if (restartAgent.isPending) {
    return (
      <div data-testid="agent-lifecycle-menu">
        <button className="af-btn" disabled>
          <RotateCcw /> Restarting…
        </button>
      </div>
    );
  }

  // A stopped Agent can only be started, so it gets a plain button rather than a
  // menu whose other entries would do nothing.
  if (agent.status !== "RUNNING") {
    if (agent.quarantinedAt) {
      return (
        <div data-testid="agent-lifecycle-menu">
          <button
            className="af-btn"
            disabled
            title="Stopped because of critical unusual activity. An owner or admin can release it from its Unusual activity tab once that's resolved."
          >
            <PlayIcon /> Stopped for unusual activity
          </button>
        </div>
      );
    }
    if (agent.suspendedAt) {
      const why =
        agent.suspensionReason === "tier"
          ? "Your organization's tier doesn't cover this agent. An owner or admin can release it in Settings, Tier."
          : "This agent is suspended and can't start.";
      return (
        <div data-testid="agent-lifecycle-menu">
          <button className="af-btn" disabled title={why}>
            <PlayIcon /> On hold
          </button>
        </div>
      );
    }
    return (
      <div data-testid="agent-lifecycle-menu">
        <button className="af-btn" disabled={busy} onClick={start}>
          <PlayIcon /> {startAgent.isPending ? "Starting…" : "Start"}
        </button>
      </div>
    );
  }

  return (
    <div className="flex" data-testid="agent-lifecycle-menu">
      <button className="af-btn" style={SEAM_LEFT} disabled={busy} onClick={pause}>
        <PauseIcon /> {stopAgent.isPending ? "Pausing…" : "Pause"}
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            className="af-btn"
            style={SEAM_RIGHT}
            disabled={busy}
            aria-label="More lifecycle actions"
          >
            <ChevronDownIcon size={13} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={pause}>
            <PauseIcon /> Pause
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={restart}>
            <RotateCcw /> Restart
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
