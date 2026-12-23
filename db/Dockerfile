# syntax=docker/dockerfile:1
# Production's Postgres (compose.prod.yaml), with the distribution's security fixes published
# since the base image was built.
FROM postgres:19.0-alpine@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8
RUN apk upgrade --no-cache
