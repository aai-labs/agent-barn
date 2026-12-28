export const EMAIL_SLACK_LINK_ID = "51ac0000-0000-4000-8000-000000000001";
export const COMMAND_SLACK_LINK_ID = "51ac0000-0000-4000-8000-000000000002";
export const NEW_SLACK_LINK_ID = "51ac0000-0000-4000-8000-000000000003";

export function mockSlackLink(overrides: Record<string, unknown> = {}) {
  return {
    id: EMAIL_SLACK_LINK_ID,
    slack_team_id: "T01ACME",
    slack_team_name: "Acme Corp",
    slack_user_id: "U01GRACE",
    slack_user_name: "Grace Hopper",
    method: "EMAIL",
    created_at: "2026-11-02T09:30:00Z",
    ...overrides,
  };
}

/** One link of each kind; the command-linked one has no names, so the page falls back to ids. */
export const mockSlackLinksOfBothMethods = [
  mockSlackLink(),
  mockSlackLink({
    id: COMMAND_SLACK_LINK_ID,
    slack_team_id: "T02LABS",
    slack_team_name: null,
    slack_user_id: "U02GRACE",
    slack_user_name: null,
    method: "COMMAND",
    created_at: "2026-11-20T15:00:00Z",
  }),
];

/** What the link Agent Barn sent in Slack when they asked for one would link the Member to. */
export function mockSlackLinkRequest(overrides: Record<string, unknown> = {}) {
  return {
    slack_team_id: "T01ACME",
    slack_team_name: "Acme Corp",
    slack_user_id: "U01GRACE",
    slack_user_name: "Grace Hopper",
    expires_at: "2099-01-01T00:00:00Z",
    ...overrides,
  };
}
