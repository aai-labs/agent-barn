import fs from "node:fs";

import PostalMime from "postal-mime";

import { buildPayload, PARSE_OPTIONS } from "../src/payload.js";

export const CONTRACT_ADDRESS = "agent+tommy-4f2a@agents.agentbarn.test";

// Builds a payload the way the Worker does: its parse options, then buildPayload.
export async function payloadFor(source, envelopeTo = CONTRACT_ADDRESS) {
  const raw = Buffer.isBuffer(source) ? source : fs.readFileSync(source);
  const parsed = await PostalMime.parse(raw, PARSE_OPTIONS);
  const headers = new Map(parsed.headers.map((entry) => [entry.key, entry.value]));
  return buildPayload(parsed, envelopeTo, headers);
}

// A message as Email Routing hands it to the handler, recording what the handler did to it.
export function inboundMessage(raw, to = CONTRACT_ADDRESS) {
  const bytes = typeof raw === "string" ? new TextEncoder().encode(raw) : raw;
  return {
    to,
    rawSize: bytes.length,
    raw: new Blob([bytes]).stream(),
    headers: new Headers(),
    rejected: null,
    setReject(reason) {
      this.rejected = reason;
    },
  };
}

export function messageWithAttachment(bytes, filename = "f.pdf") {
  const encoded = Buffer.from(bytes).toString("base64");
  const lines = [];
  for (let offset = 0; offset < encoded.length; offset += 76) lines.push(encoded.slice(offset, offset + 76));
  return Buffer.from(
    [
      "From: a@x.test",
      "To: b@y.test",
      "Subject: s",
      "Message-ID: <m@x.test>",
      "Content-Type: multipart/mixed; boundary=B",
      "",
      "--B",
      "Content-Type: text/plain",
      "",
      "hi",
      "--B",
      `Content-Type: application/pdf; name=${filename}`,
      `Content-Disposition: attachment; filename=${filename}`,
      "Content-Transfer-Encoding: base64",
      "",
      lines.join("\r\n"),
      "--B--",
      "",
    ].join("\r\n"),
  );
}

// An HTML message with images beside it, each `[filename, Content-ID]`.
export function messageShowingImages(html, images, disposition) {
  const parts = images.flatMap(([filename, contentId]) => [
    "--M",
    `Content-Type: image/png; name=${filename}`,
    `Content-ID: <${contentId}>`,
    ...(disposition ? [`Content-Disposition: ${disposition}; filename=${filename}`] : []),
    "Content-Transfer-Encoding: base64",
    "",
    "iVBORw0KGgo=",
  ]);
  return Buffer.from(
    [
      "From: a@x.test",
      "To: b@y.test",
      "Subject: s",
      "Message-ID: <m@x.test>",
      "Content-Type: multipart/mixed; boundary=M",
      "",
      "--M",
      "Content-Type: text/html",
      "",
      html,
      ...parts,
      "--M--",
      "",
    ].join("\r\n"),
  );
}
