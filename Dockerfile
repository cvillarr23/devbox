# syntax=docker/dockerfile:1
FROM node:24.21.0-bookworm-slim AS ttyd-build
ARG TTYD_COMMIT=2922cb89f518bae4d0fcf4d757a7419638fc71fc
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential cmake libjson-c-dev libwebsockets-dev libuv1-dev libssl-dev zlib1g-dev && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/tsl0922/ttyd.git /src && cd /src && git checkout "$TTYD_COMMIT" && cmake -S . -B build && cmake --build build -j2 && tar --exclude=.git --exclude=build -czf /ttyd-source.tar.gz -C /src .

FROM node:24.21.0-bookworm-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /uvx /usr/local/bin/
ARG OH_MY_ZSH_COMMIT=60c9a7a839b790cd905d0fd4419435124fd1bdc0
ARG ZELLIJ_VERSION=0.46.2
# CODEX_VERSION and CLAUDE_VERSION: .github/workflows/bump-agents.yaml opens a draft PR when npm has a newer release.
ARG CODEX_VERSION=0.180.0
ARG CLAUDE_VERSION=2.1.358
ARG KUBECTL_VERSION=v1.35.8
ARG GH_VERSION=2.105.0
ARG BAO_VERSION=2.6.1
ARG GO_VERSION=1.27.4
ARG GO_SHA256_AMD64=7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840
ARG GO_SHA256_ARM64=3392582988a273a87ab5043ee1b2c9c17a2c3c00580bf9326c47a2e0aaaeac92
ARG GOPLS_VERSION=v0.24.0
ARG CHROME_VERSION=154.0.8037.97-1
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git zsh openssh-client python3 python3-venv libjson-c5 libwebsockets17 libwebsockets-evlib-uv libuv1 libssl3 zlib1g tini xvfb x11vnc openbox novnc websockify fonts-liberation fonts-dejavu procps htop xauth jq nano less && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/ohmyzsh/ohmyzsh.git /opt/oh-my-zsh && git -C /opt/oh-my-zsh checkout "$OH_MY_ZSH_COMMIT" && rm -rf /opt/oh-my-zsh/.git
RUN curl --retry 3 --retry-all-errors -fsSLo /tmp/chrome.deb "https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/google-chrome-stable_${CHROME_VERSION}_${TARGETARCH}.deb" && apt-get update && apt-get install -y /tmp/chrome.deb && rm /tmp/chrome.deb && rm -rf /var/lib/apt/lists/*
RUN case "$TARGETARCH" in amd64) arch=x86_64 ;; arm64) arch=aarch64 ;; *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; esac && base="https://github.com/zellij-org/zellij/releases/download/v${ZELLIJ_VERSION}/zellij-${arch}-unknown-linux-musl" && curl --retry 3 --retry-all-errors -fsSLo /tmp/zellij.tar.gz "$base.tar.gz" && curl --retry 3 --retry-all-errors -fsSLo /tmp/zellij.sha256 "$base.sha256sum" && tar -xzf /tmp/zellij.tar.gz -C /tmp zellij && echo "$(cut -d' ' -f1 /tmp/zellij.sha256)  /tmp/zellij" | sha256sum -c && install -m755 /tmp/zellij /usr/local/bin/zellij && rm /tmp/zellij /tmp/zellij.tar.gz /tmp/zellij.sha256
RUN curl --retry 3 --retry-all-errors -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl" && curl --retry 3 --retry-all-errors -fsSLo /tmp/kubectl.sha256 "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl.sha256" && echo "$(cat /tmp/kubectl.sha256)  /usr/local/bin/kubectl" | sha256sum -c && chmod +x /usr/local/bin/kubectl && rm /tmp/kubectl.sha256
RUN base="https://github.com/cli/cli/releases/download/v${GH_VERSION}" && tarball="gh_${GH_VERSION}_linux_${TARGETARCH}.tar.gz" && curl --retry 3 --retry-all-errors -fsSLo "/tmp/$tarball" "$base/$tarball" && curl --retry 3 --retry-all-errors -fsSLo /tmp/gh_checksums.txt "$base/gh_${GH_VERSION}_checksums.txt" && (cd /tmp && grep " $tarball\$" gh_checksums.txt | sha256sum -c) && tar -xzf "/tmp/$tarball" -C /tmp && install -m755 "/tmp/gh_${GH_VERSION}_linux_${TARGETARCH}/bin/gh" /usr/local/bin/gh && rm -rf /tmp/gh_*
RUN base="https://github.com/openbao/openbao/releases/download/v${BAO_VERSION}" && tarball="openbao_${BAO_VERSION}_linux_${TARGETARCH}.tar.gz" && curl --retry 3 --retry-all-errors -fsSLo "/tmp/$tarball" "$base/$tarball" && curl --retry 3 --retry-all-errors -fsSLo /tmp/bao_checksums.txt "$base/checksums.txt" && (cd /tmp && grep " $tarball\$" bao_checksums.txt | sha256sum -c) && tar -xzf "/tmp/$tarball" -C /tmp bao && install -m755 /tmp/bao /usr/local/bin/bao && rm -f /tmp/bao /tmp/bao_checksums.txt "/tmp/$tarball"
RUN case "$TARGETARCH" in amd64) sha="$GO_SHA256_AMD64" ;; arm64) sha="$GO_SHA256_ARM64" ;; *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; esac && tarball="go${GO_VERSION}.linux-${TARGETARCH}.tar.gz" && curl --retry 3 --retry-all-errors -fsSLo "/tmp/$tarball" "https://go.dev/dl/$tarball" && echo "$sha  /tmp/$tarball" | sha256sum -c && tar -xzf "/tmp/$tarball" -C /usr/local && rm -f "/tmp/$tarball" && GOPATH=/tmp/gopath GOCACHE=/tmp/gocache GOBIN=/usr/local/bin /usr/local/go/bin/go install "golang.org/x/tools/gopls@${GOPLS_VERSION}" && chmod -R u+w /tmp/gopath && rm -rf /tmp/gopath /tmp/gocache
RUN npm install -g @openai/codex@${CODEX_VERSION} @anthropic-ai/claude-code@${CLAUDE_VERSION} && npm cache clean --force
COPY --from=ttyd-build /src/build/ttyd /usr/local/bin/ttyd
COPY --from=ttyd-build /ttyd-source.tar.gz /usr/local/share/devbox/ttyd-source.tar.gz
LABEL org.opencontainers.image.source="https://github.com/cvillarr23/devbox"
LABEL org.opencontainers.image.licenses="MIT"
WORKDIR /opt/devbox
COPY requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
COPY app app
# Root owns the code, so the devbox user can't cache bytecode: without this every start compiles it again.
RUN /opt/venv/bin/python -m compileall -q app
COPY .claude-plugin .claude-plugin
COPY plugins plugins
COPY bin bin
COPY config config
RUN usermod -l devbox node && groupmod -n devbox node && usermod -d /home/devbox devbox && mkdir -p /home/devbox/.claude /home/devbox/.codex /home/devbox/.config/gh /home/devbox/.ssh /home/devbox/.kube /workspace /data /etc/devbox && chown -R 1000:1000 /home/devbox /workspace /data && PYTHONPATH=/opt/devbox/app /opt/venv/bin/python -c 'from pathlib import Path; from devbox.install.bootstrap import install_hooks; install_hooks(Path("/opt/devbox/app"), "/home/devbox", managed=True)' && chown -R 1000:1000 /home/devbox
ENV PATH="/opt/devbox/bin:/opt/venv/bin:/usr/local/go/bin:${PATH}" HOME=/home/devbox SHELL=/bin/zsh DEVBOX_STATE_DIR=/data DEVBOX_WORKSPACE=/workspace DEVBOX_ENVIRONMENTS=/etc/devbox/environments.yaml BROWSER=/opt/devbox/bin/devbox-open DISABLE_AUTOUPDATER=1 PLAYWRIGHT_MCP_SANDBOX=false PLAYWRIGHT_MCP_CONFIG=/opt/devbox/config/playwright-mcp.json
USER 1000:1000
EXPOSE 7680
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/opt/devbox/bin/entrypoint"]
