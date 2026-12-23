// Pages whose URL fragment holds a secret that must survive logging in. Only these keep their
// fragment in the tab while the session that ended is renewed; any other page's fragment is dropped.
export const FRAGMENT_RETURN_PATHS = [
  // The link Agent Barn sends in Slack: /dashboard/{organization_id}/slack-link#<secret>.
  /^\/dashboard\/[^/]+\/slack-link$/,
];
