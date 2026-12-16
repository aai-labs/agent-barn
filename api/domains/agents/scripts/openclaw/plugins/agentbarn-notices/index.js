const CONNECTION_SESSION = /(?:^|:)connection:/;
const CHAT_REQUEST_RUN = "chatcmpl_";
const RESUME_MESSAGE = "Your previous turn was interrupted by a gateway restart";

const resumesConnectionTurn = (event, ctx) =>
  CONNECTION_SESSION.test(ctx?.sessionKey ?? "") &&
  Boolean(ctx?.runId) &&
  !ctx.runId.startsWith(CHAT_REQUEST_RUN) &&
  (event?.cleanedBody ?? "").includes(RESUME_MESSAGE);

export default {
  id: "agentbarn-notices",
  name: "Agent Barn notices",
  description: "End OpenClaw's own resume of an interrupted Connection turn",
  register(api) {
    api.on("before_agent_reply", (event, ctx) => (resumesConnectionTurn(event, ctx) ? { handled: true } : undefined));
  },
};
