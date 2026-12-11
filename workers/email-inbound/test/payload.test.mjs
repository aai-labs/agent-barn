import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { chunkedBase64, toBase64 } from "../src/payload.js";
import { messageShowingImages, payloadFor } from "./support.mjs";

const path = (relative) => fileURLToPath(new URL(relative, import.meta.url));
const CONTRACT_PAYLOAD = path("../contract/inbound-payload.json");

// contract/inbound-payload.json is generated, never hand-written. After changing
// buildPayload or contract/inbound.eml, regenerate it with: UPDATE_CONTRACT=1 pnpm test
test("the contract payload is what buildPayload makes of the contract message", async () => {
  const payload = await payloadFor(path("../contract/inbound.eml"));
  if (process.env.UPDATE_CONTRACT) fs.writeFileSync(CONTRACT_PAYLOAD, `${JSON.stringify(payload, null, 2)}\n`);

  assert.deepEqual(payload, JSON.parse(fs.readFileSync(CONTRACT_PAYLOAD, "utf8")));
});

test("an attached email is forwarded and an image the body embeds is named as left out", async () => {
  const payload = await payloadFor(path("../contract/inbound.eml"));

  assert.deepEqual(
    payload.attachments.map((file) => [file.filename, file.content_type]),
    [["Quote.eml", "message/rfc822"]],
  );
  assert.match(Buffer.from(payload.attachments[0].content, "base64").toString(), /Team plan: 40 EUR per seat/);
  assert.deepEqual(payload.skipped_attachments, [
    { filename: "logo.png", content_type: "image/png", reason: "embedded" },
  ]);
});

test("a file attached inside multipart/related with a Content-ID is still forwarded", async () => {
  const payload = await payloadFor(path("fixtures/related-pdf.eml"));

  assert.deepEqual(payload.attachments, [
    { filename: "q.pdf", content_type: "application/pdf", content: "JVBERi0x" },
  ]);
  assert.deepEqual(payload.skipped_attachments, []);
});

test("a named file with a Content-ID outside multipart/related is a file, not layout", async () => {
  const payload = await payloadFor(path("fixtures/mixed-pdf-content-id.eml"));

  assert.deepEqual(payload.attachments, [
    { filename: "q.pdf", content_type: "application/pdf", content: "JVBERi0x" },
  ]);
  assert.deepEqual(payload.skipped_attachments, []);
});

test("an image is layout only when the body shows its whole Content-ID, not one that starts the same", async () => {
  const payload = await payloadFor(path("fixtures/cid-prefix.eml"));

  assert.deepEqual(
    payload.attachments.map((file) => file.filename),
    ["holiday.png"],
  );
  assert.deepEqual(payload.skipped_attachments, [
    { filename: "logo.png", content_type: "image/png", reason: "embedded" },
  ]);
});

// [what the body holds, the images beside it, which are layout, which are files]
for (const [name, html, images, embedded, forwarded] of [
  [
    "an apostrophe inside a double-quoted reference is part of the Content-ID",
    `<img src="cid:O'Neil@x.test">`,
    [["logo.png", "O'Neil@x.test"]],
    ["logo.png"],
    [],
  ],
  [
    "a percent-encoded reference names the one part it decodes to",
    `<img src="cid:photo%2Fx@x.test">`,
    [["shown.png", "photo/x@x.test"], ["file.png", "photo%2Fx@x.test"]],
    ["shown.png"],
    ["file.png"],
  ],
  [
    "Content-IDs that differ only in case are different parts",
    `<img src="cid:Photo@x.test">`,
    [["shown.png", "Photo@x.test"], ["file.png", "photo@x.test"]],
    ["shown.png"],
    ["file.png"],
  ],
  [
    "single-quoted, unquoted, stylesheet and entity-escaped references are all read whole",
    `<img src='cid:a"b@x.test'><img src=CID:c@x.test><p style="background:url('cid:d@x.test')"><img src="cid:e&amp;f@x.test">`,
    [["a.png", 'a"b@x.test'], ["c.png", "c@x.test"], ["d.png", "d@x.test"], ["e.png", "e&f@x.test"], ["file.png", "a@x.test"]],
    ["a.png", "c.png", "d.png", "e.png"],
    ["file.png"],
  ],
]) {
  test(`${name}`, async () => {
    const payload = await payloadFor(messageShowingImages(html, images));

    assert.deepEqual(payload.skipped_attachments.map((file) => [file.filename, file.reason]), embedded.map((file) => [file, "embedded"]));
    assert.deepEqual(payload.attachments.map((file) => file.filename), forwarded);
  });
}

test("bytes of every length encode to standard base64 on either path", () => {
  for (const length of [0, 1, 2, 3, 24575, 24576, 24577, 100_000]) {
    const bytes = crypto.randomBytes(length);
    const expected = bytes.toString("base64");

    assert.equal(chunkedBase64(new Uint8Array(bytes)), expected);
    assert.equal(toBase64(new Uint8Array(bytes)), expected);
  }
});

for (const encoder of ["native", "chunked"]) {
  test(`an 8 MiB attachment is forwarded intact within a Worker isolate's 128 MB heap (${encoder} base64)`, () => {
    const run = spawnSync(
      process.execPath,
      ["--max-old-space-size=128", path("large-attachment.mjs"), "8", encoder],
      { encoding: "utf8" },
    );

    assert.equal(run.status, 0, run.stderr.slice(0, 2000));
  });
}
