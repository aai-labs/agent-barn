import assert from "node:assert/strict";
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

test("an accepted message is neither rejected nor failed", async () => {
  apiAnswers(202);
  const { message, done } = deliver();

  await done;
  assert.equal(message.rejected, null);
});

// Throwing is what makes Cloudflare answer with a temporary 4xx, so the sender's server retries.
for (const [name, answer] of [
  ["an unavailable API", 503],
  ["a request that timed out", new DOMException("The operation timed out", "TimeoutError")],
  ["a network failure", new TypeError("fetch failed")],
]) {
  test(`${name} fails the delivery for a retry instead of bouncing the sender`, async () => {
    apiAnswers(answer);
    const { message, done } = deliver();

    await assert.rejects(done);
    assert.equal(message.rejected, null);
  });
}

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
