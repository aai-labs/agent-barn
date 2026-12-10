/** A link an Agent sent so a person adds, or replaces the key of, one of its connections. */
export type ConnectionChatLink = {
  /** The page's path and query on this web app, carrying only `name`, `base_url` or `connection`. */
  href: string;
  /** The connection whose key is replaced; set only on a replace link. */
  connection: string | null;
  name: string | null;
  baseUrl: string | null;
};

/** The most cards one message shows; further links stay plain links. */
export const MAX_CONNECTION_LINK_CARDS = 3;

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const LINK = new RegExp(`https?://[^\\s/)\\]>"'<]+/connect/(${UUID})/(${UUID})(?:\\?([^\\s)\\]>"'<]*))?`, "gi");

/** The base URL to show and prefill: http(s) only, with any user name or password taken out. */
function cleanBaseUrl(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    if (!url.username && !url.password) return value;
    url.username = "";
    url.password = "";
    return url.href.endsWith("/") && !value.endsWith("/") ? url.href.slice(0, -1) : url.href;
  } catch {
    return null;
  }
}

/**
 * The connection links for `agentId` in `organizationId`, on this web app's `host`, that `text`
 * holds, in order and once each.
 *
 * The Agent builds the link from the configured web app address (`connect_policy_md`), so a link
 * to another host, Organization or Agent is not this page and stays a plain link. The card's link
 * keeps only the parameters the page reads, so nothing else the text carried travels with it.
 */
export function connectionLinksIn(
  text: string,
  organizationId: string,
  agentId: string,
  host: string,
): ConnectionChatLink[] {
  const found: ConnectionChatLink[] = [];
  for (const match of text.matchAll(LINK)) {
    let url: URL;
    try {
      url = new URL(match[0].replace(/&amp;/g, "&"));
    } catch {
      continue;
    }
    if (url.host.toLowerCase() !== host.toLowerCase()) continue;
    if (match[1].toLowerCase() !== organizationId.toLowerCase()) continue;
    if (match[2].toLowerCase() !== agentId.toLowerCase()) continue;

    const connection = url.searchParams.get("connection")?.trim() || null;
    const name = connection ? null : url.searchParams.get("name")?.trim() || null;
    const baseUrl = connection ? null : cleanBaseUrl(url.searchParams.get("base_url"));
    const query = new URLSearchParams();
    if (connection) query.set("connection", connection);
    if (name) query.set("name", name);
    if (baseUrl) query.set("base_url", baseUrl);
    const search = query.toString().replace(/\+/g, "%20");
    const href = `/connect/${organizationId}/${agentId}${search ? `?${search}` : ""}`;

    if (!found.some((seen) => seen.href === href)) found.push({ href, connection, name, baseUrl });
    if (found.length === MAX_CONNECTION_LINK_CARDS) break;
  }
  return found;
}
