# syntax=docker/dockerfile:1.7
# Pizzabi remote development image. No credentials or user data are baked in.
FROM ubuntu:24.04

ARG NODE_MAJOR=26
ARG ANDROID_CMDLINE_TOOLS_REVISION=15859902
ARG ANDROID_CMDLINE_TOOLS_SHA256=4e4c464f145a7512b57d088ac6c278c03c9eea610886b35a5e0804e74eedf583
ARG BUILD_SOURCE_REVISION=unknown

LABEL org.opencontainers.image.title="Pizzabi Ubuntu Remote Development"
LABEL org.opencontainers.image.description="Ubuntu 24.04 remote development image with Rust, Node, Java, Android SDK, SSH and coding-agent CLIs."
LABEL org.opencontainers.image.source="https://github.com/imanpr33trai/pizzabi-rdp"
LABEL org.opencontainers.image.revision="${BUILD_SOURCE_REVISION}"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=Etc/UTC \
    JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
    ANDROID_HOME=/opt/android-sdk \
    ANDROID_SDK_ROOT=/opt/android-sdk \
    RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/home/remote/.cargo \
    PATH=/home/remote/.local/bin:/home/remote/.opencode/bin:/opt/cargo/bin:/opt/android-sdk/cmdline-tools/latest/bin:/opt/android-sdk/platform-tools:/opt/android-sdk/emulator:/usr/lib/jvm/java-21-openjdk-amd64/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# Install OS packages once, instead of during every runner session.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl wget gnupg unzip zip p7zip-full xz-utils zstd file \
      git openssh-server sudo build-essential pkg-config cmake ninja-build \
      clang lldb vim nano tmux htop btop ripgrep fd-find bat tree fzf \
      zsh fish neovim jq procps iproute2 iputils-ping netcat-openbsd \
      python3 python3-pip python3-venv \
      kitty-terminfo ncurses-term \
      openjdk-21-jdk pigz \
      docker.io docker-compose-v2 \
      qemu-kvm qemu-system-x86 qemu-utils cpu-checker \
      libvirt-daemon-system libvirt-clients bridge-utils \
      libpulse0 libxkbfile1 libnss3 libx11-6 libxcomposite1 libxcursor1 \
      libxi6 libxtst6 libasound2t64 libxrandr2 libxdamage1 libxfixes3 \
      libxrender1 libgl1 libglu1-mesa libdrm2 libgbm1 \
    && rm -rf /var/lib/apt/lists/*

# GitHub CLI from its signed official apt repository.
RUN install -d -m 0755 /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
       -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod 0644 /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
       > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

# Node.js 26 from the signed NodeSource repository.
RUN install -d -m 0755 /usr/share/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
       | gpg --dearmor -o /usr/share/keyrings/nodesource.gpg \
    && chmod 0644 /usr/share/keyrings/nodesource.gpg \
    && NODE_ARCH="$(dpkg --print-architecture)" \
    && case "$NODE_ARCH" in amd64|arm64) ;; *) echo "Unsupported NodeSource architecture: $NODE_ARCH"; exit 1 ;; esac \
    && printf 'Types: deb\nURIs: https://deb.nodesource.com/node_%s.x\nSuites: nodistro\nComponents: main\nArchitectures: %s\nSigned-By: /usr/share/keyrings/nodesource.gpg\n' "$NODE_MAJOR" "$NODE_ARCH" \
       > /etc/apt/sources.list.d/nodesource.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install --global oh-my-codex \
    && node --version \
    && npm --version \
    && omx --help >/dev/null \
    && rm -rf /var/lib/apt/lists/*

# Rust stable is baked into the image; user-installed cargo binaries and
# registry data continue to live in the persisted CARGO_HOME.
RUN mkdir -p /opt/cargo /opt/rustup \
    && curl --proto "=https" --tlsv1.2 -sSf https://sh.rustup.rs \
       | env CARGO_HOME=/opt/cargo RUSTUP_HOME=/opt/rustup sh -s -- -y --profile minimal --default-toolchain stable \
    && env CARGO_HOME=/opt/cargo RUSTUP_HOME=/opt/rustup PATH="/opt/cargo/bin:$PATH" rustup component add rustfmt clippy \
    && rustc --version \
    && cargo --version

# Android SDK API 36 and the emulator system image are preinstalled.
# The host /dev/kvm device is still injected at runtime by the runner workflow.
RUN mkdir -p "$ANDROID_HOME/cmdline-tools" \
    && TMP_DIR="$(mktemp -d)" \
    && TOOL_ARCHIVE="$TMP_DIR/commandlinetools-linux.zip" \
    && curl -fL --retry 3 --retry-delay 2 \
       "https://dl.google.com/android/repository/commandlinetools-linux-${ANDROID_CMDLINE_TOOLS_REVISION}_latest.zip" \
       -o "$TOOL_ARCHIVE" \
    && echo "${ANDROID_CMDLINE_TOOLS_SHA256}  $TOOL_ARCHIVE" | sha256sum -c - \
    && mkdir -p "$TMP_DIR/extracted" "$ANDROID_HOME/cmdline-tools/latest" \
    && unzip -q "$TOOL_ARCHIVE" -d "$TMP_DIR/extracted" \
    && cp -a "$TMP_DIR/extracted/cmdline-tools/." "$ANDROID_HOME/cmdline-tools/latest/" \
    && rm -rf "$TMP_DIR" \
    && set +o pipefail \
    && yes | sdkmanager --sdk_root="$ANDROID_HOME" --licenses \
    && set -o pipefail \
    && sdkmanager --sdk_root="$ANDROID_HOME" \
       "platform-tools" \
       "platforms;android-36" \
       "build-tools;36.0.0" \
       "emulator" \
       "system-images;android-36;google_apis;x86_64" \
    && chmod -R a+rX "$ANDROID_HOME"

# The remote user exists in the image. Runtime setup still injects its SSH key,
# creates persistent-state symlinks and applies host Docker/KVM group IDs.
RUN useradd --create-home --shell /bin/bash remote \
    && mkdir -p /home/remote/.local/bin /home/remote/.opencode/bin /workspace \
    && chown -R remote:remote /home/remote /workspace

USER remote
WORKDIR /home/remote
RUN set -Eeuo pipefail; \
    export PATH="$HOME/.local/bin:$HOME/.opencode/bin:$PATH"; \
    curl -fsSL https://claude.ai/install.sh | bash; \
    curl -fsSL https://opencode.ai/v2/install | bash; \
    curl -fsSL https://herdr.dev/install.sh | sh; \
    curl -fsSL https://chatgpt.com/codex/install.sh | sh; \
    command -v claude; \
    command -v opencode; \
    command -v herdr; \
    command -v codex; \
    claude --version; \
    opencode --version; \
    herdr --version; \
    codex --version

USER root
COPY --chmod=0755 docker/ubuntu-remote/image-check.sh /usr/local/bin/pizzabi-image-check
RUN printf 'build_source_revision=%s\n' "$BUILD_SOURCE_REVISION" > /etc/pizzabi-image-release \
    && printf 'built_at_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> /etc/pizzabi-image-release \
    && /usr/local/bin/pizzabi-image-check

EXPOSE 2222
WORKDIR /workspace
CMD ["sleep", "infinity"]
