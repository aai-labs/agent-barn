import { NextResponse, type NextRequest } from "next/server";

/**
 * A Share Link page (/s/{token}) shows text written outside the Organization on the same
 * origin as signed-in dashboard sessions, so it gets its own strict Content Security
 * Policy with a per-request nonce: only Next's own scripts run (an injected inline script
 * has no nonce), nothing loads from another origin, and the page can't be framed or submit
 * a form. Every other route is left untouched.
 */
export function proxy(request: NextRequest) {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const isDev = process.env.NODE_ENV === "development";
  const policy = [
    "default-src 'none'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    // Next's dev tools style themselves inline; a production page has no such styles.
    isDev ? "style-src 'self' 'unsafe-inline'" : `style-src 'self' 'nonce-${nonce}'`,
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src 'self'${isDev ? " ws: wss:" : ""}`,
    "manifest-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "object-src 'none'",
  ].join("; ");

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", policy);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", policy);
  response.headers.set("X-Robots-Tag", "noindex, nofollow");
  // The token is the whole credential: never send it to a site a link points to.
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}

// Only the page itself: /s and deeper paths fall to the dashboard's prerendered 404,
// whose scripts carry no nonce.
export const config = {
  matcher: ["/s/:token"],
};
