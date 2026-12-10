export const MAX_BODY_CHARS = 100_000;

// The shape below is a contract with the Python Email Platform Plugin's
// normalize_inbound. Both sides are pinned to contract/inbound-payload.json;
// changing a key here without changing that file fails the tests on both sides.
export function buildPayload(parsed, envelopeTo, headers) {
  const sender = parsed.from ?? {};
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
    attachments: attachmentList(parsed.attachments),
    skipped_attachments: skippedList(parsed.attachments),
  };
}

// postal-mime marks a part `related` when it sits in multipart/related and
// carries a Content-ID. Only those the sender did not mark as an attachment are
// layout (signature logos, pasted screenshots); a file a client attached there
// is still a file.
function isEmbedded(attachment) {
  return Boolean(attachment.related) && attachment.disposition !== "attachment";
}

function attachmentList(raw) {
  return (raw ?? [])
    .filter((attachment) => !isEmbedded(attachment) && bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      content: toBase64(bytesOf(attachment.content)),
    }));
}

// Every part left behind is named, so the Agent can say what it did not get.
function skippedList(raw) {
  return (raw ?? [])
    .filter((attachment) => isEmbedded(attachment) || !bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      reason: isEmbedded(attachment) ? "embedded" : "unreadable",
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
