# syntax=docker/dockerfile:1

# Debian archive host. The default CDN resolves to a Fastly edge that is
# sometimes badly degraded (seen at ~30KB/s, stalling builds for over an hour).
# Override with a nearby full mirror to recover, e.g.:
#   docker build --build-arg APT_MIRROR=mirror.csclub.uwaterloo.ca ...
# It must carry BOTH /debian and /debian-security — many mirrors (ftp.us,
# cloudflaremirrors) serve only the former and break apt-get update.
ARG APT_MIRROR=deb.debian.org

FROM rust:1-slim-bookworm AS rust-build
ARG APT_MIRROR
# Handles both the classic sources.list and the deb822 .sources layout.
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

FROM node:22-bookworm-slim
ARG APT_MIRROR
COPY --from=rust-build /out/bin/ /usr/local/bin/

ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    PIP_BREAK_SYSTEM_PACKAGES=1

RUN set -eu; \
    if [ "$APT_MIRROR" != "deb.debian.org" ]; then \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
      sed -i "s|deb\.debian\.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/*.sources 2>/dev/null || true; \
    fi

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    apt-get update && \
    apt-get install -y --no-install-recommends git curl jq ripgrep ca-certificates tini poppler-utils

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

RUN uv python install 3.12 && \
    ln -sf "$(uv python find 3.12)" /usr/local/bin/python3 && \
    chmod -R o+rX /opt/python

# The shared libraries and fonts a headless Chrome needs, but no browser: Chromium
# stays out of the image. Web access goes through the shared firecrawl service
# (service.py gates on fc_api_key and fc_base_url; helmfile wires
# FIRECRAWL_API_KEY into agentFirecrawlApiKey and values.yaml defaults
# agentFirecrawlBaseUrl to the ClusterIP). Launching chromium and loading two
# real pages measured 573MiB in-pod, which a 1Gi cap cannot absorb alongside
# V8's heap, and leaving the browser out kept ~1.47GB off the image.
#
# An Agent whose Organization turns on Browser (docs/features/agent-browser.md)
# gets agent-browser and Chrome for Testing installed into its own volume at
# start, and needs a size with at least a 2Gi memory limit. Those need these
# libraries; without them Chrome fails on libglib-2.0.so.0. Measured on
# node:22-bookworm-slim (2026-12-09) they add 52MB, so every Agent carries them
# and there is still one image per runtime.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    apt-get update && \
    apt-get install -y --no-install-recommends \
      libglib2.0-0 libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libdbus-1-3 \
      libcups2 libxkbcommon0 libasound2 libgbm1 libxcomposite1 libxdamage1 \
      libxfixes3 libxrandr2 libpango-1.0-0 libcairo2 libx11-6 libxcb1 libxext6 \
      libexpat1 fonts-liberation fonts-noto-color-emoji

RUN npm install -g openclaw@2026.8.2

# Scheduled agent turns keep Agent Barn's compulsory tools on top of a job's own toolsAllow.
COPY agentbarn-cron-compulsory-tools.js patch-cron-compulsory-tools.mjs /tmp/
RUN node /tmp/patch-cron-compulsory-tools.mjs "$(npm root -g)/openclaw/dist" /tmp/agentbarn-cron-compulsory-tools.js && \
    rm /tmp/agentbarn-cron-compulsory-tools.js /tmp/patch-cron-compulsory-tools.mjs

# A bot's "stop" and /approve reach the plugin hooks instead of OpenClaw's fast paths.
COPY patch-bot-fast-commands.mjs /tmp/
RUN node /tmp/patch-bot-fast-commands.mjs "$(npm root -g)/openclaw/dist" && rm /tmp/patch-bot-fast-commands.mjs

# In Watch mode OpenClaw's guarded downloads use the egress proxy instead of connecting directly.
COPY patch-egress-proxy.mjs /tmp/
RUN node /tmp/patch-egress-proxy.mjs "$(npm root -g)/openclaw/dist" && rm /tmp/patch-egress-proxy.mjs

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

RUN mkdir -p /opt/openclaw-preinstalled/npm && \
    npm install --prefix /opt/openclaw-preinstalled/npm \
      @openclaw/msteams@2026.8.2 \
      @vectorize-io/hindsight-openclaw@0.13.0 \
      @vectorize-io/hindsight-client@0.8.6 && \
    chown -R node:node /opt/openclaw-preinstalled

COPY patch-hindsight-manifest.mjs /tmp/patch-hindsight-manifest.mjs
RUN node /tmp/patch-hindsight-manifest.mjs \
      /opt/openclaw-preinstalled/npm/node_modules/@vectorize-io/hindsight-openclaw/openclaw.plugin.json && \
    rm /tmp/patch-hindsight-manifest.mjs

USER node

ENTRYPOINT ["/usr/bin/tini", "--"]
