import assert from "node:assert/strict";
import fs from "node:fs";
import { afterEach, test } from "node:test";

import worker from "../src/index.js";
import { inboundMessage, messageWithAttachment } from "./support.mjs";

const ENV = { INBOUND_URL: "https://api.test/inbound", EMAIL_INBOUND_SECRET: "secret" };
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

function apiAnswers(answer) {
  globalThis.fetch = async () => {
    if (answer instanceof Error) throw answer;
    return new Response("{}", { status: answer });
  };
}

function deliver() {
  const message = inboundMessage(messageWithAttachment(Buffer.from("%PDF")));
  return { message, done: worker.email(message, ENV) };
}

test("a message past the parser's limits is bounced, not failed for a retry that cannot succeed", async () => {
  let posted = false;
  globalThis.fetch = async () => {
    posted = true;
    return new Response("{}", { status: 202 });
  };
  // Multipart nested deeper than the parser reads.
  const depth = 300;
  const lines = ["From: a@x.test", "To: b@y.test", "Subject: s", "Message-ID: <deep@x.test>"];
  for (let level = 0; level < depth; level += 1) lines.push(`Content-Type: multipart/mixed; boundary=b${level}`, "", `--b${level}`);
  lines.push("Content-Type: text/plain", "", "hi");
  for (let level = depth - 1; level >= 0; level -= 1) lines.push(`--b${level}--`);
  const message = inboundMessage(lines.join("\r\n"));

  await worker.email(message, ENV);

  assert.equal(message.rejected, "Message could not be read");
  assert.equal(posted, false);
});

test("an accepted message is neither rejected nor failed", async () => {
  apiAnswers(202);
  const { message, done } = deliver();

  await done;
  assert.equal(message.rejected, null);
});

// Throwing is what makes Cloudflare answer with a temporary 4xx, so the sender's server retries.
for (const [name, answer] of [
  ["an unavailable API", 503],
  ["an API that timed the request out", 408],
  ["an API that is rate limiting", 429],
  ["a network failure", new TypeError("fetch failed")],
]) {
  test(`${name} fails the delivery for a retry instead of bouncing the sender`, async () => {
    apiAnswers(answer);
    const { message, done } = deliver();

    await assert.rejects(done);
    assert.equal(message.rejected, null);
  });
}

test("a request the API never answers is aborted at the deadline and failed for a retry", async (t) => {
  const deadlines = [];
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  t.mock.method(AbortSignal, "timeout", (milliseconds) => {
    deadlines.push(milliseconds);
    return timeout(20);
  });
  // An API that only stops when the request is aborted; unaborted, it would answer in the end.
  globalThis.fetch = (_url, init) =>
    new Promise((resolve, reject) => {
      if (!init.signal) return resolve(new Response("{}", { status: 202 }));
      init.signal.addEventListener("abort", () => reject(init.signal.reason));
    });
  const { message, done } = deliver();

  await assert.rejects(done, { name: "TimeoutError" });
  assert.equal(message.rejected, null);
  assert.deepEqual(deadlines, [60_000]);
});

test("an attached email with no Content-Disposition is forwarded as a file, not folded into the body", async () => {
  let posted;
  globalThis.fetch = async (_url, init) => {
    posted = JSON.parse(init.body);
    return new Response("{}", { status: 202 });
  };
  const raw = fs.readFileSync(new URL("fixtures/undisposed-email.eml", import.meta.url));

  await worker.email(inboundMessage(raw), ENV);

  assert.deepEqual(
    posted.attachments.map((file) => [file.filename, file.content_type]),
    [["", "message/rfc822"]],
  );
  assert.match(Buffer.from(posted.attachments[0].content, "base64").toString(), /Team plan: 40 EUR per seat/);
  assert.equal(posted.text.trim(), "Forwarding the quote.");
});

test("a message the API refuses is bounced to the sender", async () => {
  apiAnswers(401);
  const { message, done } = deliver();

  await done;
  assert.match(message.rejected, /HTTP 401/);
});

test("a message over the inbound size limit is bounced without being read", async () => {
  apiAnswers(new Error("must not be called"));
  const message = { ...inboundMessage("x"), rawSize: 25 * 1024 * 1024 + 1 };

  await worker.email(message, ENV);
  assert.equal(message.rejected, "Message too large");
});
