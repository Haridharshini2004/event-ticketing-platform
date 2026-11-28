# Builds the React app, then serves it from Caddy, which also proxies the API.
FROM node:22.12-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
# Playwright is only for e2e tests; skip its browser download.
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM caddy:2.8.4-alpine
COPY docker/prod/Caddyfile /etc/caddy/Caddyfile
COPY --from=web /web/dist /srv
