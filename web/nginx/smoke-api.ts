// A stand-in for the Product API in the nginx smoke test (smoke-test.sh).
//
// It answers every request with what it received, so the test can see what nginx forwarded:
// the method, the path, the Cookie and Authorization headers, and whether a body came (its
// Content-Length or Transfer-Encoding: Bun drops a GET's body before the handler). It sets
// a cookie, which nginx must not pass back. A Share Link token of `upstream-fails` gets a 500.
// `/__last` tells how many requests reached it, itself excluded, and what the last one was.

let received = 0;
let last: Record<string, unknown> | null = null;

Bun.serve({
  port: 8000,
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/__last") return Response.json({ count: received, last });
    received += 1;
    last = {
      method: request.method,
      path: url.pathname,
      cookie: request.headers.get("cookie"),
      authorization: request.headers.get("authorization"),
      body: request.headers.get("content-length") ?? request.headers.get("transfer-encoding"),
    };
    if (url.pathname.includes("/shared-transcripts/upstream-fails/")) {
      return Response.json({ error: "failing on purpose" }, { status: 500 });
    }
    return Response.json(last, { headers: { "Set-Cookie": "from_api=1; Path=/" } });
  },
});
