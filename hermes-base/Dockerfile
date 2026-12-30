# syntax=docker/dockerfile:1

# Debian archive host — see openclaw-base/Dockerfile for the rationale. Must
# carry both /debian and /debian-security. Override with:
#   docker build --build-arg APT_MIRROR=mirror.csclub.uwaterloo.ca ...
ARG APT_MIRROR=deb.debian.org

FROM rust:1-slim-bookworm AS rust-build
ARG APT_MIRROR
RUN set -eu; \
    if [ "$APT_MIRROR" != "deb.debian.org" ]; then \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/*.sources 2>/dev/null || true; \
    fi
RUN apt-get update && apt-get install -y --no-install-recommends \
      git pkg-config libssl-dev ca-certificates && rm -rf /var/lib/apt/lists/*

WORKDIR /src
# aai-cli main after Custom API landed (PR #30); keep both runtimes on this revision.
ARG AAI_CLI_COMMIT=826339ad92c874ca8fe93035ae75be8631e5a4ba
COPY aai-token-url.patch /tmp/aai-token-url.patch
COPY aai-apollo-routing.patch /tmp/aai-apollo-routing.patch
RUN git init repo && \
    git -C repo remote add origin https://github.com/aai-labs/aai-cli.git && \
    git -C repo fetch --depth 1 origin "$AAI_CLI_COMMIT" && \
    git -C repo checkout --detach FETCH_HEAD && \
    git -C repo apply /tmp/aai-token-url.patch && \
    git -C repo apply /tmp/aai-apollo-routing.patch && \
    cargo install --path repo --root /out --locked

FROM nousresearch/hermes-agent:v2026.8.19
ARG APT_MIRROR

ENV HERMES_WRITE_SAFE_ROOT=/opt/data:/workspace

# The gateway contract captures this client; memory must not install dependencies at boot.
RUN uv pip install --python /opt/hermes/.venv/bin/python 'hindsight-client==0.6.1'

# Keep /v1/runs approvals while explicitly resuming durable DM/thread history.
COPY patch-run-session-history.py /tmp/patch-run-session-history.py
RUN python3 /tmp/patch-run-session-history.py && rm /tmp/patch-run-session-history.py
COPY patch-bot-connected-status.py /tmp/patch-bot-connected-status.py
RUN python3 /tmp/patch-bot-connected-status.py && rm /tmp/patch-bot-connected-status.py
COPY patch-bot-cron-delivery.py /tmp/patch-bot-cron-delivery.py
RUN python3 /tmp/patch-bot-cron-delivery.py && rm /tmp/patch-bot-cron-delivery.py
# Scheduled jobs always get every tool; a job's own enabled_toolsets is not honoured.
COPY patch-cron-toolsets.py /tmp/patch-cron-toolsets.py
RUN python3 /tmp/patch-cron-toolsets.py && rm /tmp/patch-cron-toolsets.py
# WhatsApp pairing must not exit while it is still writing the linked device's credentials.
COPY patch-whatsapp-pair-flush.py /tmp/patch-whatsapp-pair-flush.py
RUN python3 /tmp/patch-whatsapp-pair-flush.py && rm /tmp/patch-whatsapp-pair-flush.py
# In Watch mode WhatsApp must use the egress proxy, and the platform's own Telegram must not.
COPY patch-egress-proxy.py /tmp/patch-egress-proxy.py
RUN python3 /tmp/patch-egress-proxy.py && rm /tmp/patch-egress-proxy.py

COPY --from=rust-build /out/bin/ /usr/local/bin/

# WhatsApp bridge dependencies. Upstream ships the bridge source without node_modules
# and runs `npm install` when the adapter or pairing first starts it, which would need
# npm registry egress from the pod and land the modules on the PVC. Installing here and
# writing the adapter's freshness stamp (sha256 of package.json, first 16 hex) skips
# that. The directory is handed to hermes because a read-only bridge directory makes
# Hermes mirror the source, without node_modules, into HERMES_HOME.
RUN cd /opt/hermes/scripts/whatsapp-bridge && \
    npm ci --omit=dev --no-audit --no-fund && \
    sha256sum package.json | cut -c1-16 > node_modules/.hermes-pkg-hash && \
    chown -R hermes:hermes /opt/hermes/scripts/whatsapp-bridge

RUN set -eu; \
    if [ "$APT_MIRROR" != "deb.debian.org" ]; then \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/*.sources 2>/dev/null || true; \
    fi

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        tini \
        jq \
        ripgrep \
        fd-find \
        poppler-utils \
        ffmpeg \
        imagemagick \
        sqlite3 \
        unzip \
        zip \
        ca-certificates \
    && ln -sf /usr/bin/fdfind /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/*

# Upstream ships a newer libsqlite3 in /usr/local/lib than Debian's sqlite3
# executable was compiled against. Keep the upstream library available to
# Hermes, but make the CLI load Debian's matching library explicitly.
COPY --chmod=0755 sqlite3-wrapper /usr/local/bin/sqlite3

# Browser (docs/features/agent-browser.md). The upstream image already carries Playwright's
# Chrome headless shell under /opt/hermes/.playwright; Hermes's own browser_* tools drive it
# through the agent-browser CLI. agent-browser is pinned to the version Hermes's tool is
# written against (AGENT_BROWSER_NPX_SPEC in tools/browser_tool.py; the smoke test fails when
# the two part). Only the linux-x64 binary is kept: the package ships one per platform.
#
# The Chrome is hidden by default: with PLAYWRIGHT_BROWSERS_PATH cleared, Hermes finds no
# browser and offers no browser tools. An Agent with Browser on is pointed at the link below
# through AGENT_BROWSER_EXECUTABLE_PATH; the link sits off PATH so nothing finds it by name.
ARG AGENT_BROWSER_VERSION=0.26.0
RUN npm install -g --no-audit --no-fund "agent-browser@${AGENT_BROWSER_VERSION}" && \
    find /usr/local/lib/node_modules/agent-browser/bin -name 'agent-browser-*' \
      ! -name 'agent-browser-linux-x64' -delete && \
    npm cache clean --force && \
    mkdir -p /opt/agentbarn && \
    chrome="$(ls -d /opt/hermes/.playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell)" && \
    [ "$(printf '%s\n' "$chrome" | wc -l)" -eq 1 ] && \
    ln -s "$chrome" /opt/agentbarn/chrome-headless-shell
ENV PLAYWRIGHT_BROWSERS_PATH=

# gog (gogcli) — Google Workspace CLI used by the google_workspace integration. Pinned:
# the OAuth scopes the API requests mirror this version's service map, and auth-state
# formats have changed across releases.
#
# Downloaded to a file rather than piped into tar: /bin/sh has no pipefail, so in a
# pipeline the step's exit status is tar's, and a curl that dies mid-transfer could
# leave a truncated-but-extractable binary behind a passing build. Staging the
# tarball lets gzip's CRC reject a partial download before anything is unpacked.
# The retries cover github.com resetting the connection, which has failed CI builds
# on its own (release assets are served from a CDN that occasionally drops us).
ARG GOG_VERSION=0.37.0
RUN curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 15 \
      -o /tmp/gogcli.tar.gz \
      "https://github.com/openclaw/gogcli/releases/download/v${GOG_VERSION}/gogcli_${GOG_VERSION}_linux_amd64.tar.gz" && \
    tar -xzf /tmp/gogcli.tar.gz -C /usr/local/bin ./gog && \
    rm -f /tmp/gogcli.tar.gz && \
    chmod 755 /usr/local/bin/gog

# GOG_HOME lives under /home/hermes so gog's state is rebuilt from the credential on
# every boot rather than persisting. This directory has to be created explicitly: the
# hermes user's home is /opt/data (the PVC), and /home is root-owned and empty upstream,
# so the agent could not otherwise create anything here.
RUN mkdir -p /home/hermes && chown hermes:hermes /home/hermes

ARG CLOUD_CLIS=false
ENV CLOUD_CLIS=${CLOUD_CLIS}

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    if [ "$CLOUD_CLIS" = "true" ]; then \
        apt-get update && \
        apt-get install -y --no-install-recommends gnupg unzip && \
        curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 15 \
            "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip && \
        unzip -q /tmp/awscliv2.zip -d /tmp && \
        /tmp/aws/install && \
        rm -rf /tmp/awscliv2.zip /tmp/aws && \
        curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 15 \
            https://packages.cloud.google.com/apt/doc/apt-key.gpg \
            | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg && \
        echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
            > /etc/apt/sources.list.d/google-cloud-sdk.list && \
        apt-get update && \
        apt-get install -y --no-install-recommends google-cloud-cli && \
        curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 15 \
            https://packages.microsoft.com/keys/microsoft.asc \
            | gpg --dearmor -o /usr/share/keyrings/microsoft.gpg && \
        echo "deb [arch=amd64 signed-by=/usr/share/keyrings/microsoft.gpg] https://packages.microsoft.com/repos/azure-cli/ bookworm main" \
            > /etc/apt/sources.list.d/azure-cli.list && \
        apt-get update && \
        apt-get install -y --no-install-recommends azure-cli && \
        rm -rf /var/lib/apt/lists/*; \
    fi

USER hermes

ENTRYPOINT ["/usr/bin/tini", "--"]
