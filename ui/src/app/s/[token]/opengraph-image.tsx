import { ImageResponse } from "next/og";

export const alt = "A conversation shared from Agent Barn";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

/** The same generic card for every Shared Transcript: it never reads the transcript. */
export default function Image() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          padding: "80px",
          background: "#fbfaf8",
          color: "#1a1815",
        }}
      >
        <div style={{ fontSize: 36, color: "#6a655c", marginBottom: 24 }}>Agent Barn</div>
        <div style={{ fontSize: 72, fontWeight: 600, letterSpacing: "-0.02em" }}>A shared conversation</div>
      </div>
    ),
    size,
  );
}
