/** A workflow or run page that a chat message links to. */
export type WorkflowChatLink = { kind: "run" | "workflow" | "proposal"; id: string };

/** The most cards one message shows; further links stay plain links. */
export const MAX_CHAT_LINK_CARDS = 3;

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const PAGE = new RegExp(`/dashboard/(${UUID})/workflows\\?([^\\s)\\]>"'<]+)`, "gi");
const ID = new RegExp(`^${UUID}$`, "i");

/**
 * The run and workflow pages of `organizationId` that `text` links to, in order and once each.
 *
 * Agents share `run_page_url` and a workflow's or proposal's `page_url`; any host is accepted because the
 * Agent's links use the configured web app address. Links into another Organization are left
 * as they are.
 */
export function workflowLinksIn(text: string, organizationId: string): WorkflowChatLink[] {
  const found: WorkflowChatLink[] = [];
  for (const match of text.matchAll(PAGE)) {
    if (match[1].toLowerCase() !== organizationId.toLowerCase()) continue;
    const query = new URLSearchParams(match[2].replace(/&amp;/g, "&"));
    const proposalId = query.get("workflowProposal");
    const runId = query.get("workflowRun");
    const workflowId = query.get("workflow");
    const link: WorkflowChatLink | null =
      proposalId && ID.test(proposalId)
        ? { kind: "proposal", id: proposalId.toLowerCase() }
        : runId && ID.test(runId)
          ? { kind: "run", id: runId.toLowerCase() }
          : workflowId && ID.test(workflowId)
            ? { kind: "workflow", id: workflowId.toLowerCase() }
            : null;
    if (link && !found.some((seen) => seen.kind === link.kind && seen.id === link.id)) found.push(link);
    if (found.length === MAX_CHAT_LINK_CARDS) break;
  }
  return found;
}

/** Names one message's link to one proposal. */
export function proposalLinkKey(messageId: string, proposalId: string): string {
  return `${messageId}/${proposalId}`;
}

/**
 * The proposal links in `messages`, oldest first, that an earlier message already shows as a card.
 *
 * Agent Barn posts each proposal itself and the Agent may link to it again, but there is one
 * thing to confirm, so the conversation shows it once.
 */
export function repeatedProposalLinks(messages: { id: string; content: string }[], organizationId: string): string[] {
  const shown = new Set<string>();
  const repeated: string[] = [];
  for (const message of messages) {
    for (const link of workflowLinksIn(message.content, organizationId)) {
      if (link.kind !== "proposal") continue;
      if (shown.has(link.id)) repeated.push(proposalLinkKey(message.id, link.id));
      shown.add(link.id);
    }
  }
  return repeated;
}
