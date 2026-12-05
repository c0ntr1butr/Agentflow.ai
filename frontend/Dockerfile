# Builds the React console and serves it with Caddy, which also proxies /api
# (including the decisions WebSocket) to the backend, so everything is same-origin.
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --legacy-peer-deps --no-audit --no-fund
COPY . .
# Empty backend URL -> the console calls the relative path /api.
ENV REACT_APP_BACKEND_URL=""
ENV GENERATE_SOURCEMAP=false
RUN npx craco build

FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/build /srv
