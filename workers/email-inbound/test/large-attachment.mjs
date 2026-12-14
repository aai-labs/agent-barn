// Run by payload.test.mjs under --max-old-space-size=128, the size of a Worker isolate:
// the whole handler, from the raw stream to the JSON body it posts.
import assert from "node:assert/strict";
import crypto from "node:crypto";

import worker from "../src/index.js";
import { inboundMessage, messageWithAttachment } from "./support.mjs";

// "chunked" takes away the runtime's own encoder, as on a runtime that has none.
if (process.argv[3] === "chunked") delete Uint8Array.prototype.toBase64;

const size = Number(process.argv[2]) * 1024 * 1024;
const file = crypto.randomBytes(size);
const digest = crypto.createHash("sha256").update(file).digest("hex");

let posted;
globalThis.fetch = async (_url, init) => {
  posted = init.body;
  return new Response("{}", { status: 202 });
};

const message = inboundMessage(messageWithAttachment(file));
await worker.email(message, { INBOUND_URL: "https://api.test/inbound", EMAIL_INBOUND_SECRET: "s" });

assert.equal(message.rejected, null);
const [attachment] = JSON.parse(posted).attachments;
assert.equal(crypto.createHash("sha256").update(Buffer.from(attachment.content, "base64")).digest("hex"), digest);
console.log(`heapUsed=${Math.round(process.memoryUsage().heapUsed / 1048576)}MiB rss=${Math.round(process.memoryUsage().rss / 1048576)}MiB`);
