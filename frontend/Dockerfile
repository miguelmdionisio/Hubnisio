# syntax=docker/dockerfile:1
# The production web server: build the app, then serve it with Caddy (compose.prod.yaml).
FROM node:24.23.0-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54 AS build
WORKDIR /app
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
# The brackets make the workspace file optional.
COPY package.json pnpm-lock.yaml pnpm-workspace.yam[l] ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

# Caddy, built here: its published image lags behind the security fixes of Go and of the
# libraries it uses (versions in caddy/go.mod).
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS caddy
WORKDIR /build
COPY caddy/go.mod caddy/go.sum ./
RUN go mod download
COPY caddy/main.go ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /caddy .

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# The distribution's security fixes published since the base image was built.
RUN apk upgrade --no-cache
# A plain copy, without the image's capability to bind low ports, which a container without
# capabilities can't start. It listens on 8080 and 8081.
RUN rm /usr/bin/caddy
COPY --from=caddy /caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
USER 1000:1000
EXPOSE 8080 8081
