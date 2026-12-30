import type { LeftoverKind, Leftovers, LeftoverVerdict, SourceState } from "../schemas";
import { formatAge } from "../utils";
import { EmptyRow, ExpandableList, Section } from "./section";

const KIND_LABELS: Record<LeftoverKind, string> = {
  deployment: "Deployment",
  service: "Service",
  volume: "Volume",
  config_map: "ConfigMap",
  secret: "Secret",
};

const VERDICTS: Record<LeftoverVerdict, { label: string; color: string; explanation: string }> = {
  leftover: {
    label: "Leftover",
    color: "var(--err)",
    explanation: "The agent was deleted, but these objects are still here.",
  },
  no_proof: {
    label: "No proof",
    color: "var(--warn)",
    explanation: "No agent has this id, and nothing records it being deleted. Check before removing anything.",
  },
};

function description(leftovers: Leftovers) {
  if (!leftovers.reportedAt) {
    return "Objects of deleted agents still in the namespace. ConfigMaps and Secrets show once the daily leftover report has run.";
  }
  return `Objects of deleted agents still in the namespace. ConfigMaps and Secrets are from the daily leftover report, ${formatAge(leftovers.reportedAt)}.`;
}

/**
 * Deleted agents' objects still in the namespace, as the leftover report judges them. Nothing
 * here removes them. An agent with no proof that it was deleted is listed apart from the leftovers.
 */
export function LeftoversPanel({
  leftovers,
  total,
  states,
}: {
  leftovers: Leftovers;
  total: number;
  states: (SourceState | undefined)[];
}) {
  const missing = states.find((state) => state !== undefined && state !== "available");
  return (
    <Section title="Leftover objects" testId="environment-leftovers" description={description(leftovers)}>
      {leftovers.agents.length === 0 ? (
        <EmptyRow state={missing}>No objects of deleted agents.</EmptyRow>
      ) : (
        <ExpandableList total={total} testId="leftover-agents">
          {leftovers.agents.map((agent) => {
            const verdict = VERDICTS[agent.verdict];
            return (
              <li
                key={agent.agentId}
                className="px-4 py-2.5 text-[13px]"
                data-testid="leftover-agent"
                data-verdict={agent.verdict}
              >
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="min-w-0 truncate font-mono text-[12.5px]" style={{ color: "var(--ink)" }}>
                    agent-{agent.agentId}
                  </span>
                  <span className="ml-auto text-[12px]" style={{ color: verdict.color }} title={verdict.explanation}>
                    {verdict.label}
                  </span>
                </div>
                <p className="m-0 mt-1 text-[12px]" style={{ color: "var(--ink-4)" }}>
                  {agent.kinds.map((kind) => KIND_LABELS[kind]).join(", ")}
                  {agent.verdict === "no_proof" && ` · ${verdict.explanation}`}
                </p>
              </li>
            );
          })}
        </ExpandableList>
      )}
    </Section>
  );
}
