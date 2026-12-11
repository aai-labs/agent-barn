export const MAX_BODY_CHARS = 100_000;

// Without this postal-mime folds an attached email that carries no
// Content-Disposition into the body text, and the Agent never gets it as a file.
export const PARSE_OPTIONS = { rfc822Attachments: true };

// The shape below is a contract with the Python Email Platform Plugin's
// normalize_inbound. Both sides are pinned to contract/inbound-payload.json;
// changing a key here without changing that file fails the tests on both sides.
export function buildPayload(parsed, envelopeTo, headers) {
  const sender = parsed.from ?? {};
  const shown = shownContentIds(parsed.html);
  return {
    to: envelopeTo,
    from: sender.address ?? "",
    from_name: sender.name ?? "",
    subject: parsed.subject ?? "",
    text: (parsed.text || parsed.html || "").slice(0, MAX_BODY_CHARS),
    message_id: parsed.messageId ?? "",
    in_reply_to: parsed.inReplyTo ?? "",
    // postal-mime types `references` as a single space-separated string, not a list.
    references: referenceList(parsed.references),
    auto_submitted: header(headers, "auto-submitted"),
    precedence: header(headers, "precedence"),
    list_id: header(headers, "list-id"),
    received_at: receivedAt(parsed.date),
    attachments: attachmentList(parsed.attachments, shown),
    skipped_attachments: skippedList(parsed.attachments, shown),
  };
}

// Layout, not a file the sender chose to attach: an image with a Content-ID that
// the HTML body shows or the sender's client marked inline (signature logos,
// pasted screenshots). postal-mime's own `related` flag cannot decide this: in
// 2.4.4 it is set on every part with a Content-ID, wherever the part sits.
// Anything marked as an attachment, and any file that is not an image, is a file.
function isEmbedded(attachment, shown) {
  if (attachment.disposition === "attachment" || !attachment.contentId) return false;
  if (!String(attachment.mimeType ?? "").startsWith("image/")) return false;
  return attachment.disposition === "inline" || shown.has(contentId(attachment.contentId));
}

function contentId(raw) {
  return raw.trim().replace(/^<|>$/g, "").toLowerCase();
}

// Every Content-ID the HTML body shows, whole: `cid:photo@x.test.other` must not
// also claim the part whose ID is `photo@x.test`.
function shownContentIds(html) {
  const shown = new Set();
  for (const [, reference] of String(html ?? "").matchAll(/cid:([^"'\s<>)]+)/gi)) {
    shown.add(contentId(reference));
    try {
      shown.add(contentId(decodeURIComponent(reference)));
    } catch {
      // Not percent-encoded after all; the literal form above stands.
    }
  }
  return shown;
}

function attachmentList(raw, shown) {
  return (raw ?? [])
    .filter((attachment) => !isEmbedded(attachment, shown) && bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      content: toBase64(bytesOf(attachment.content)),
    }));
}

// Every part left behind is named, so the Agent can say what it did not get.
function skippedList(raw, shown) {
  return (raw ?? [])
    .filter((attachment) => isEmbedded(attachment, shown) || !bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      reason: isEmbedded(attachment, shown) ? "embedded" : "unreadable",
    }));
}

function bytesOf(content) {
  if (content instanceof Uint8Array) return content;
  if (content instanceof ArrayBuffer) return new Uint8Array(content);
  return null;
}

const BASE64_CHUNK_BYTES = 3 * 8192;

// postal-mime's own `attachmentEncoding: "base64"` builds the string a byte at a
// time and exhausts a 128 MB isolate at about 8 MiB, so the bytes are encoded
// here. The chunk is a multiple of 3 so no piece but the last is padded.
export function toBase64(bytes) {
  if (typeof bytes.toBase64 === "function") return bytes.toBase64();
  return chunkedBase64(bytes);
}

export function chunkedBase64(bytes) {
  const pieces = [];
  for (let offset = 0; offset < bytes.length; offset += BASE64_CHUNK_BYTES) {
    pieces.push(btoa(String.fromCharCode.apply(null, bytes.subarray(offset, offset + BASE64_CHUNK_BYTES))));
  }
  return pieces.join("");
}

function referenceList(raw) {
  return String(raw ?? "")
    .split(/\s+/)
    .filter((entry) => entry.startsWith("<"));
}

function header(headers, name) {
  return headers?.get(name) ?? "";
}

function receivedAt(raw) {
  const parsed = raw ? new Date(raw) : new Date();
  return (Number.isNaN(parsed.getTime()) ? new Date() : parsed).toISOString();
}
