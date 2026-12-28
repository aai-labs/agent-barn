import PostalMime from "postal-mime";

import { buildPayload, PARSE_OPTIONS } from "./payload.js";

const MAX_INBOUND_BYTES = 25 * 1024 * 1024;
// Longer than the API's own deadline for storing attachments, so the API answers first.
const REQUEST_TIMEOUT_MS = 60_000;
// The 4xx answers that mean "not now" rather than "not this message".
const TRANSIENT_STATUSES = new Set([408, 429]);

// Agent Barn owns every admission decision — sender policy, automated-mail guards,
// threading. This Worker only parses and forwards, so the rules stay in the Python
// plugin where they are tested. Deliberately absent: any SPF/DKIM/DMARC check.
// Worker-delivered mail carries no Authentication-Results header and an
// ARC-Authentication-Results of only "arc=none" (cloudflare/workerd#6740), so reading
// them would pass everything. Cloudflare's MX already rejects DMARC failures upstream.

export default {
  async email(message, env) {
    if (message.rawSize > MAX_INBOUND_BYTES) {
      message.setReject("Message too large");
      return;
    }

    let parsed;
    try {
      parsed = await PostalMime.parse(message.raw, PARSE_OPTIONS);
    } catch (error) {
      // The parser refuses a message past its own limits (MIME parts, nesting, header
      // size, addresses in a forward) with an EMAX... code. A retry would be refused
      // the same way, so the sender gets a bounce instead of a temporary failure.
      if (!String(error?.code).startsWith("EMAX")) throw error;
      message.setReject("Message could not be read");
      return;
    }
    const payload = buildPayload(parsed, message.to, message.headers);

    // A timeout, a network error, a 5xx, a 408 or a 429 is thrown, never rejected: Cloudflare
    // then answers the sending server with a temporary 4xx and it retries. The API may
    // still have accepted the message, and it drops the retry by Message-ID, so the
    // sender gets neither a bounce for mail that arrived nor two replies.
    const response = await fetch(env.INBOUND_URL, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.EMAIL_INBOUND_SECRET}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    if (response.status >= 500 || TRANSIENT_STATUSES.has(response.status)) {
      throw new Error(`Agent Barn is unavailable (HTTP ${response.status})`);
    }

    // Any other 4xx will not change on a retry, so the sender gets a bounce they can act on.
    if (!response.ok) {
      message.setReject(`Agent Barn rejected the message (HTTP ${response.status})`);
    }
  },
};
