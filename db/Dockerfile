# syntax=docker/dockerfile:1
# Production's Postgres (compose.prod.yaml), with the distribution's security fixes published
# since the base image was built.
FROM postgres:18.7-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5
RUN apk upgrade --no-cache
