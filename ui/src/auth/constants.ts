// Routes that render without the authenticated providers (no /auth/me, no
// redirect-to-login). Invite/reset links are followed while logged out, so they must be
// public — otherwise the account gate bounces the user to /login before the form shows.
export const PUBLIC_PATHS = [
  "/login",
  "/signup",
  "/set-password",
  "/reset-password",
  "/forgot-password",
  // Shared Transcripts: read by anyone holding the Share Link, never with dashboard credentials.
  "/s",
];

// Pages whose URL fragment holds a secret that must survive logging in. Only these keep their
// fragment in the tab while the session that ended is renewed; any other page's fragment is dropped.
export const FRAGMENT_RETURN_PATHS = [
  // The link Agent Barn sends in Slack: /dashboard/{organization_id}/slack-link#<secret>.
  /^\/dashboard\/[^/]+\/slack-link$/,
];
