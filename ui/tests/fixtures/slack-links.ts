export const EMAIL_SLACK_LINK_ID = "51ac0000-0000-4000-8000-000000000001";
export const CODE_SLACK_LINK_ID = "51ac0000-0000-4000-8000-000000000002";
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

/** One link of each kind; the code-linked one has no names, so the page falls back to ids. */
export const mockSlackLinksOfBothMethods = [
  mockSlackLink(),
  mockSlackLink({
    id: CODE_SLACK_LINK_ID,
    slack_team_id: "T02LABS",
    slack_team_name: null,
    slack_user_id: "U02GRACE",
    slack_user_name: null,
    method: "CODE",
    created_at: "2026-11-20T15:00:00Z",
  }),
];
