"""Serves one platform volume's size, use and free space for Prometheus (AF-544).

Runs as a sidecar beside the pod that owns the volume, with the volume mounted read-only.
The figures are the file system's own counters (statvfs, as `df` and the Agents' health
servers in api/domains/agents/scripts/*/healthz-server.* compute them), never a walk of the
files. The claim's name comes from the pod spec, never from the volume's contents.

The same file ships in helm/monitoring/files and helm/postgres/files; the monitoring
chart's tests fail when the two differ.

Environment: CLAIM (the volume claim's name), VOLUME_PATH (default /volume), PORT (default 9101).
"""

import http.server
import os

SERIES = (
    ("platform_volume_size_bytes", "Size of the platform volume as its file system reports it"),
    ("platform_volume_used_bytes", "Bytes in use on the platform volume"),
    ("platform_volume_available_bytes", "Bytes that can still be written to the platform volume"),
)


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metrics_text(path: str, claim: str) -> str:
    """The volume's figures in the Prometheus text format, or nothing when it cannot be read."""
    try:
        fs = os.statvfs(path)
    except OSError:
        return ""
    blocks = (fs.f_blocks, fs.f_blocks - fs.f_bfree, fs.f_bavail)
    lines: list[str] = []
    for (name, help_text), count in zip(SERIES, blocks, strict=True):
        lines += [
            f"# HELP {name} {help_text}",
            f"# TYPE {name} gauge",
            f'{name}{{claim="{_label(claim)}"}} {count * fs.f_frsize}',
        ]
    return "\n".join(lines) + "\n"


def make_server(port: int, path: str, claim: str) -> http.server.HTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/metrics":
                self.send_error(404)
                return
            body = metrics_text(path, claim).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return http.server.HTTPServer(("", port), Handler)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "9101"))
    make_server(port, os.environ.get("VOLUME_PATH", "/volume"), os.environ["CLAIM"]).serve_forever()
