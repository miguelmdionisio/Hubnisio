# The nightly backup (M5 S4): Postgres's own tools and restic, nothing else of the hub's.
# restic, built here: the released binary carries Go libraries with known vulnerabilities. The
# module proxy checks the source against Go's checksum database.
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS restic
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src
RUN go mod download github.com/restic/restic@v0.20.0 \
    && cp -r "$(go env GOMODCACHE)/github.com/restic/restic@v0.20.0/." . \
    && chmod -R u+w . \
    && go get golang.org/x/net@v0.64.0 \
    && go build -trimpath -ldflags="-s -w -X main.version=0.20.0" -o /usr/local/bin/restic ./cmd/restic

FROM postgres:18.7-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5
# Fixes released since the image was built.
RUN apk upgrade --no-cache
COPY --from=restic /usr/local/bin/restic /usr/local/bin/restic
COPY --chmod=0755 backup.sh /usr/local/bin/backup
# For a repository on this machine (tests); a new volume takes the folder's owner.
RUN mkdir /repo && chown 10001:10001 /repo
ENV HOME=/tmp RESTIC_CACHE_DIR=/tmp/restic-cache
# The same user as the hub's own containers, so one owner can read the secrets folder.
USER 10001:10001
ENTRYPOINT ["backup"]
CMD ["loop"]
