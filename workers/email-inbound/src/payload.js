export const MAX_BODY_CHARS = 100_000;

// Without this postal-mime folds an attached email that carries no
// Content-Disposition into the body text, and the Agent never gets it as a file.
export const PARSE_OPTIONS = { rfc822Attachments: true };

// The shape below is a contract with the Python Email Platform Plugin's
// normalize_inbound. Both sides are pinned to contract/inbound-payload.json;
// changing a key here without changing that file fails the tests on both sides.
export function buildPayload(parsed, envelopeTo, headers) {
  // A message with more than one From header names no sender, and the API drops a
  // message without one. Which of the headers a mail check or a mail client reads is
  // not the same everywhere, so none of them is taken as the address to admit.
  const fromHeaders = (parsed.headers ?? []).filter((entry) => entry.key === "from").length;
  const sender = fromHeaders > 1 ? {} : (parsed.from ?? {});
  return {
    to: envelopeTo,
    from: sender.address ?? "",
    from_name: sender.name ?? "",
    // Who else the sender addressed, so a reply can copy them. The API decides
    // which of them are allowed; the Worker only reports what the headers say.
    header_to: addressList(parsed.to),
    cc: addressList(parsed.cc),
    // A subject folded over several lines keeps the whitespace it was folded on, which
    // can be a tab or a run of spaces. It is read as one line with single spaces.
    subject: (parsed.subject ?? "").replace(/\s+/g, " ").trim(),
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

// Every part postal-mime does not make the body is forwarded as a file, images the
// body shows included (signature logos, pasted photos). Telling layout from a file
// the sender meant to send needs the HTML read for `cid:` references, and each way
// of reading it either dropped real files or could fail the whole message.
function attachmentList(raw) {
  return (raw ?? [])
    .filter((attachment) => bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      content: toBase64(bytesOf(attachment.content)),
    }));
}

// A part whose bytes could not be read is named, so the Agent can say what it did not get.
function skippedList(raw) {
  return (raw ?? [])
    .filter((attachment) => !bytesOf(attachment.content))
    .map((attachment) => ({
      filename: attachment.filename ?? "",
      content_type: attachment.mimeType ?? "",
      reason: "unreadable",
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

// postal-mime gives `{name, address}` entries, or `{name, group: [...]}` for a
// named group, so groups are unfolded into their members.
function addressList(raw) {
  return (raw ?? [])
    .flatMap((entry) => entry.group ?? [entry])
    .map((entry) => entry.address ?? "")
    .filter(Boolean);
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
