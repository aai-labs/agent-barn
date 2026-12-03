import { ImageResponse } from "next/og";

/** The same generic unfurl card for every Shared Transcript: it never reads a transcript. */
export function GET() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", background: "#f5f5f3" }}>
        <div style={{ height: 16, background: "linear-gradient(90deg, #ee5a1c, #f6b51b)" }} />
        <div
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            padding: "0 80px",
            color: "#17181b",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 20, fontSize: 36, fontWeight: 600, marginBottom: 32 }}>
            <svg width="56" height="56" viewBox="0 0 32 32">
              <path
                fill="#ee5a1c"
                fillRule="evenodd"
                d="M10 2h11v4h4v4h3v18H2V10h4V6h4zM10 17v4h15v-4zM10 25v3h15v-3z"
              />
            </svg>
            Agent Barn
          </div>
          <div style={{ fontSize: 84, fontWeight: 700, letterSpacing: "-0.035em", lineHeight: 1.02 }}>A shared</div>
          <div style={{ fontSize: 84, fontWeight: 700, letterSpacing: "-0.035em", lineHeight: 1.02, color: "#ee5a1c" }}>
            conversation
          </div>
        </div>
      </div>
    ),
    { width: 1200, height: 630, headers: { "Cache-Control": "public, max-age=86400" } },
  );
}
