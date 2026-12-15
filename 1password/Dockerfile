FROM 1password/op:2.43.0@sha256:8e751969bdf5aa4e809486b1c49f5aff7ef342e0e4eabe7abbfc233c22543524 AS onepassword
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

FROM python:3.15.2-slim-bookworm@sha256:498829c717b1e59fc42f0e7865eafe4e04ca0f70a3769d4ae70ba218df54507c AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /opt/collector
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev --all-extras --no-editable

FROM python:3.15.2-slim-bookworm@sha256:498829c717b1e59fc42f0e7865eafe4e04ca0f70a3769d4ae70ba218df54507c
LABEL org.opencontainers.image.source="https://github.com/subimagesec/collectors" \
      org.opencontainers.image.title="1Password metadata collector" \
      org.opencontainers.image.description="Customer-operated 1Password metadata collection for Cartography"
COPY --from=onepassword /usr/local/bin/op /usr/local/bin/op
COPY --from=build /opt/collector/.venv /opt/collector/.venv
RUN groupadd --gid 10001 collector \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin collector \
    && install -d -o collector -g collector /data \
    && install -d -m 0755 /usr/share/licenses/onepassword-sdk
COPY --chmod=0644 third-party/onepassword-sdk-LICENSE /usr/share/licenses/onepassword-sdk/LICENSE
ENV PATH="/opt/collector/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OP_CONFIG_DIR=/tmp/op \
    OP_CACHE=false
USER 10001:10001
WORKDIR /data
ENTRYPOINT ["onepassword-collector"]
CMD []
