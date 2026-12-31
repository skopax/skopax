ARG BASE_IMAGE=ghcr.io/skopax/skopax
ARG SKOPAX_VERSION=0.9.10

FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS build

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY skopax_managed_redis/ ./skopax_managed_redis/
RUN pip install --no-cache-dir --root-user-action=ignore --no-deps --target /plugins .

FROM ${BASE_IMAGE}:${SKOPAX_VERSION}

COPY --from=build /plugins /usr/local/lib/python3.15/site-packages/
