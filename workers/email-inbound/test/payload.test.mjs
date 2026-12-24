import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { chunkedBase64, toBase64 } from "../src/payload.js";
import { CONTRACT_ADDRESS, messageShowingImages, payloadFor } from "./support.mjs";

const path = (relative) => fileURLToPath(new URL(relative, import.meta.url));
const CONTRACT_PAYLOAD = path("../contract/inbound-payload.json");

// contract/inbound-payload.json is generated, never hand-written. After changing
// buildPayload or contract/inbound.eml, regenerate it with: UPDATE_CONTRACT=1 bun run test
test("the contract payload is what buildPayload makes of the contract message", async () => {
  const payload = await payloadFor(path("../contract/inbound.eml"));
  if (process.env.UPDATE_CONTRACT) fs.writeFileSync(CONTRACT_PAYLOAD, `${JSON.stringify(payload, null, 2)}\n`);

  assert.deepEqual(payload, JSON.parse(fs.readFileSync(CONTRACT_PAYLOAD, "utf8")));
});

test("everyone the sender addressed is forwarded as bare addresses, groups unfolded", async () => {
  const payload = await payloadFor(path("../contract/inbound.eml"));

  assert.deepEqual(payload.header_to, ["agent+tommy-4f2a@agents.agentbarn.test", "ops@acme.test"]);
  assert.deepEqual(payload.cc, ["lead@acme.test", "kim@acme.test", "outsider@elsewhere.test"]);
});

test("a subject folded over several lines is forwarded as one line with single spaces", async () => {
  const folded = "From: a@acme.test\r\nSubject: Offer for the\r\n    spring   tender\r\n\tand the next one\r\n\r\nbody\r\n";

  const payload = await payloadFor(Buffer.from(folded));

  assert.equal(payload.subject, "Offer for the spring tender and the next one");
});

// The API drops a message with no sender. The parser names none when a From header's
// display text and its angle address disagree on what the address is, so no reader of
// the header can be shown one sender while another is checked against the allowlist.
for (const from of ["Jane @ ACME <jane@acme.test>", "boss@acme.test <evil@x.test>", "<jane@acme.test> <evil@x.test>"]) {
  test(`a From header that does not name one address forwards no sender: ${from}`, async () => {
    const payload = await payloadFor(Buffer.from(`From: ${from}\r\nSubject: hi\r\n\r\nbody\r\n`));

    assert.equal(payload.from, "");
  });
}

test("a From header with a quoted name that looks like an address forwards the angle address", async () => {
  const payload = await payloadFor(Buffer.from('From: "boss@acme.test" <jane@acme.test>\r\nSubject: hi\r\n\r\nbody\r\n'));

  assert.equal(payload.from, "jane@acme.test");
});

test("a message with more than one From header forwards no sender", async () => {
  const payload = await payloadFor(
    Buffer.from("From: Jane <jane@acme.test>\r\nfrom: evil@x.test\r\nSubject: hi\r\n\r\nbody\r\n"),
  );

  assert.equal(payload.from, "");
  assert.equal(payload.from_name, "");
});

test("a message with no Cc forwards empty recipient lists", async () => {
  const payload = await payloadFor(Buffer.from("From: a@acme.test\r\nSubject: hi\r\n\r\nbody\r\n"));

  assert.deepEqual(payload.header_to, []);
  assert.deepEqual(payload.cc, []);
});

// A forward names other people, but only the forwarder chose who the reply reaches:
// the forwarded message's own To and Cc are never read as recipients.
test("an inline forward copies only who the forwarder addressed, not who the original was sent to", async () => {
  const forward = [
    "From: Tadas <tadas@acme.test>",
    `To: ${CONTRACT_ADDRESS}`,
    "Cc: lead@acme.test",
    "Subject: Fwd: tender",
    "",
    "Please investigate.",
    "",
    "---------- Forwarded message ---------",
    "From: <mailer@acme.test>",
    "To: <sales-staff@acme.test>",
    "Cc: everyone@acme.test",
    "Subject: tender",
    "",
    "Notice text.",
    "",
  ].join("\r\n");

  const payload = await payloadFor(Buffer.from(forward));

  assert.deepEqual(payload.header_to, [CONTRACT_ADDRESS]);
  assert.deepEqual(payload.cc, ["lead@acme.test"]);
});

test("a forward attached as an email copies nobody from inside the attachment", async () => {
  const forward = [
    "From: Tadas <tadas@acme.test>",
    `To: ${CONTRACT_ADDRESS}`,
    "Subject: Fwd: tender",
    "MIME-Version: 1.0",
    'Content-Type: multipart/mixed; boundary="b"',
    "",
    "--b",
    "Content-Type: text/plain",
    "",
    "Please investigate.",
    "--b",
    "Content-Type: message/rfc822",
    'Content-Disposition: attachment; filename="tender.eml"',
    "",
    "From: <mailer@acme.test>",
    "To: <sales-staff@acme.test>",
    "Cc: everyone@acme.test",
    "Subject: tender",
    "",
    "Notice text.",
    "--b--",
    "",
  ].join("\r\n");

  const payload = await payloadFor(Buffer.from(forward));

  assert.deepEqual(payload.header_to, [CONTRACT_ADDRESS]);
  assert.deepEqual(payload.cc, []);
  assert.deepEqual(payload.attachments.map((file) => file.filename), ["tender.eml"]);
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
