FROM oven/bun:1.5.0-alpine AS base

# Local Compose runs the dev server from this stage.
FROM base AS deps
WORKDIR /app
COPY package.json bun.lock bunfig.toml ./
RUN bun install --frozen-lockfile

FROM deps AS builder
COPY . .
RUN bun run build
# Compressed once here, as small as gzip goes, instead of lightly on every request.
RUN find dist -type f \( -name '*.js' -o -name '*.css' -o -name '*.svg' -o -name '*.html' \) -size +1k -exec gzip -9 -k {} +

# The web app is static files: nginx serves them and answers every other path with the
# app shell, so the client router takes it.
FROM nginxinc/nginx-unprivileged:1.29-alpine AS runner
# Where /llms.txt is fetched from. The server looks the name up itself, so it must be one
# the cluster DNS answers as given (a full service name).
ENV BACKEND_URL=http://agentbarn-api:8000
# Fills the config's `resolver` from the container's own resolv.conf.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 3000
