import type { ConnectionLinkTarget } from "./components/connection-link-flow";

/**
 * A link an Agent sent so a person adds, or replaces the key of, one of its connections: only
 * what the connect page reads from it (`connection`, `name`, `base_url`), and the link as written.
 */
export type ConnectionChatLink = ConnectionLinkTarget & { url: string };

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
 * to another host, Organization or Agent is not this page and stays a plain link. Only the
 * parameters the page reads are kept, so nothing else the link carried reaches the card.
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
    const link = { url: match[0], connection, name, baseUrl };
    const same = (seen: ConnectionChatLink) =>
      seen.connection === connection && seen.name === name && seen.baseUrl === baseUrl;
    if (!found.some(same)) found.push(link);
    if (found.length === MAX_CONNECTION_LINK_CARDS) break;
  }
  return found;
}

/**
 * `text` without the lines that hold only one of `links`, as the Agent is told to send it: the
 * card stands in for it. A link inside a sentence or behind link text stays where it is.
 */
export function withoutConnectionLinkLines(text: string, links: ConnectionChatLink[]): string {
  if (!links.length) return text;
  const urls = new Set(links.map((link) => link.url));
  const kept = text.split("\n").filter((line) => !urls.has(line.trim().replace(/^<(.*)>$/, "$1")));
  return kept
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
