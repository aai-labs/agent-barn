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

test("an attached email and an image the body shows are both forwarded, and the body itself is not", async () => {
  const payload = await payloadFor(path("../contract/inbound.eml"));

  assert.deepEqual(
    payload.attachments.map((file) => [file.filename, file.content_type]),
    [
      ["logo.png", "image/png"],
      ["Quote.eml", "message/rfc822"],
    ],
  );
  assert.match(Buffer.from(payload.attachments[1].content, "base64").toString(), /Team plan: 40 EUR per seat/);
  assert.deepEqual(payload.skipped_attachments, []);
  assert.match(payload.text, /What does the team plan cost\?/);
});

test("a file attached inside multipart/related with a Content-ID is forwarded", async () => {
  const payload = await payloadFor(path("fixtures/related-pdf.eml"));

  assert.deepEqual(payload.attachments, [
    { filename: "q.pdf", content_type: "application/pdf", content: "JVBERi0x" },
  ]);
  assert.deepEqual(payload.skipped_attachments, []);
});

test("a named file with a Content-ID outside multipart/related is forwarded", async () => {
  const payload = await payloadFor(path("fixtures/mixed-pdf-content-id.eml"));

  assert.deepEqual(payload.attachments, [
    { filename: "q.pdf", content_type: "application/pdf", content: "JVBERi0x" },
  ]);
  assert.deepEqual(payload.skipped_attachments, []);
});

// Nothing in the HTML decides what is a file: each of these once dropped a file or failed the
// message. `receipt.png` has the Content-ID the HTML mentions and, in the first run, no disposition.
for (const disposition of [undefined, "inline"]) {
  for (const [name, html, contentId] of [
    ["the body shows by its Content-ID", `<img src="cid:receipt@x.test">`, "receipt@x.test"],
    ["whose Content-ID only appears in alt text", `<img alt="cid:receipt@x.test" src="https://x.test/a.png">`, "receipt@x.test"],
    ["a stylesheet names with an entity that is literal there", `<style>p { background: url("cid:receipt&amp;@x.test") }</style>`, "receipt&@x.test"],
    ["beside a character reference outside Unicode", `<img src="cid:&#99999999;@x.test">`, "receipt@x.test"],
    ["the body does not mention at all", `<p>receipt attached</p>`, "receipt@x.test"],
  ]) {
    test(`an image ${name} is forwarded as a file (${disposition ?? "no"} disposition)`, async () => {
      const payload = await payloadFor(messageShowingImages(html, [["receipt.png", contentId]], disposition));

      assert.deepEqual(
        payload.attachments.map((file) => [file.filename, file.content_type]),
        [["receipt.png", "image/png"]],
      );
      assert.deepEqual(payload.skipped_attachments, []);
    });
  }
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
