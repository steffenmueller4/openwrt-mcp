# Built on Project Hummingbird's hardened images (https://hummingbird-project.io/docs/).
# The runtime image has no shell and no package manager, so every RUN happens in the
# -builder variant. Both have Python at /usr/local/sbin/python3, which is why the virtual
# environment works in both. Keep the two tags on the same Python version.
#
# All images are pinned by the digest of their multi-arch index. Dependabot updates tag and
# digest together. To look one up: docker buildx imagetools inspect <image>:<tag>

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM registry.access.redhat.com/hi/python:3.15-builder@sha256:4f17b13fdd53232ebb40caae62cb51c9170793a1c5ebb556ab7325fa717f2bf9 AS build
USER root
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON=/usr/local/sbin/python3 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
# The runtime image cannot create directories, so the one for the saved host key starts here.
RUN install -d -m 0700 /runtime/data

FROM registry.access.redhat.com/hi/python:3.15@sha256:c971c82f41ee4dacf52f94ef7f3294b167358c83a393945d4294903b2d844ba2
# AsyncSSH needs the name of the local user, and user 10001 has no entry in /etc/passwd.
ENV LOGNAME=openwrt \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENWRT_KNOWN_HOSTS=/data/known_hosts
COPY --from=build /app/.venv /app/.venv
# Existing openwrt-mcp-data volumes belong to this user ID. Changing it would make the saved
# host key unreadable.
COPY --from=build --chown=10001:10001 /runtime/data /data
COPY CHANGELOG.md LICENSE THIRD_PARTY_NOTICES.md /app/

# Set by the release build. Declared last so that they do not invalidate the layers above.
ARG VERSION="local"
ARG REVISION=""
ARG CREATED=""
ARG SOURCE="https://github.com/steffenmueller4/openwrt-mcp"
LABEL org.opencontainers.image.title="openwrt-mcp" \
      org.opencontainers.image.description="Read-only MCP server for OpenWrt routers" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="${SOURCE}"

USER 10001:10001
VOLUME /data
ENTRYPOINT ["openwrt-mcp"]
