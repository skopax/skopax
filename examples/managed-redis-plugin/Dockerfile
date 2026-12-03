ARG BASE_IMAGE=ghcr.io/skopax/skopax
ARG SKOPAX_VERSION=0.8.10

FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS build

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY skopax_managed_redis/ ./skopax_managed_redis/
RUN pip install --no-cache-dir --root-user-action=ignore --no-deps --target /plugins .

FROM ${BASE_IMAGE}:${SKOPAX_VERSION}

COPY --from=build /plugins /usr/local/lib/python3.15/site-packages/
