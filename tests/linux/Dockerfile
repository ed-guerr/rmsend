# Run rmsend's tests (and try its commands) on Linux, following the README's
# Linux install steps:
#
#   docker build -f tests/linux/Dockerfile -t rmsend-linux .
#   docker run --rm rmsend-linux                      # the test suite
#   docker run --rm -it rmsend-linux bash             # try commands by hand
#
# Nothing from your Mac goes in except the source (see .dockerignore): no
# config, no notes, no reMarkable login.

# rmapi, built as in the README (Go 1.23 or newer; Ubuntu's own Go is older).
FROM golang:1.24 AS rmapi
RUN git clone --depth 1 --branch v0.0.35 https://github.com/ddvk/rmapi.git /src \
 && cd /src && go build -trimpath -ldflags "-s -w" -o /rmapi .

FROM ubuntu:24.04
ARG TARGETARCH
ARG PANDOC=3.15
ARG TYPST=v0.15.1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl xz-utils git \
 && rm -rf /var/lib/apt/lists/*
# pandoc from its release .deb (distribution packages may predate Typst output)
RUN curl -fsSL -o /tmp/pandoc.deb \
      https://github.com/jgm/pandoc/releases/download/${PANDOC}/pandoc-${PANDOC}-1-${TARGETARCH}.deb \
 && apt-get install -y /tmp/pandoc.deb && rm /tmp/pandoc.deb
# typst from its release tarball
RUN arch=$([ "$TARGETARCH" = arm64 ] && echo aarch64 || echo x86_64) \
 && curl -fsSL https://github.com/typst/typst/releases/download/${TYPST}/typst-${arch}-unknown-linux-musl.tar.xz \
    | tar -xJ -C /tmp && mv /tmp/typst-*/typst /usr/local/bin/ && rm -rf /tmp/typst-*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

RUN useradd -m reader
USER reader
ENV PATH=/home/reader/.local/bin:$PATH
COPY --from=rmapi --chown=reader /rmapi /home/reader/.local/bin/rmapi
COPY --chown=reader . /home/reader/rmsend
WORKDIR /home/reader/rmsend
RUN uv tool install --editable . && uv sync
CMD ["uv", "run", "pytest", "-q"]
