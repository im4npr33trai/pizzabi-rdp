# Pizzabi Ubuntu Remote Image

This directory defines the prebuilt runtime image for the Pizzabi GitHub-hosted runner.

## Why this image exists

No reviewed public image is a drop-in match for the current runner. The Microsoft Universal Dev Container is a broad Ubuntu development base, but still needs the Android emulator/SDK, SSH runtime, Pizzabi agent CLIs and proxy prerequisites. Gitpod's published full image is Ubuntu 22.04, while the current runner is Ubuntu 24.04. The Cirrus Labs Android image covers Android SDK use but does not provide the rest of the Pizzabi environment.

The image therefore builds from the same official Ubuntu 24.04 base currently used by the runner and bakes in the packages that were previously downloaded on every session.

## Included

- Ubuntu 24.04
- OpenSSH server and sudo
- Node.js 26, npm and oh-my-codex
- Java 21
- Rust stable, rustfmt and Clippy
- Android command-line tools, platform-tools, API 36, build-tools 36.0.0, emulator and Google APIs x86_64 system image
- Docker CLI / Compose, QEMU/KVM userland and emulator runtime libraries
- GitHub CLI and terminal/development utilities
- Claude Code, OpenCode, Herdr and Codex CLI

The image does **not** contain SSH keys, provider API keys, OAuth credentials, workspace data, user histories, or persistent agent state. Those remain runtime secrets or mounted volumes.

The host /dev/kvm device and Docker socket are still injected by the runner workflow. An image cannot provide host kernel virtualization or a Docker daemon.

## Build and publish

The GitHub Actions workflow builds and validates the image, then publishes:

- ghcr.io/imanpr33trai/pizzabi-rdp:ubuntu24.04
- ghcr.io/imanpr33trai/pizzabi-rdp:sha-<commit>

The image smoke test checks the required tools and Android API 36 system image before publishing.

The package may need to be changed to **Public** in GitHub Packages before the fork workflow can pull it without a registry token.

## Rollout

The existing arch-remote.yml workflow continues using ubuntu:24.04 until this image has built successfully, the GHCR package is readable from the fork, and a complete remote-runner smoke test has passed. Only then should the runner workflow switch to the immutable sha tag.

## Encrypted persistent state

Runner snapshots are also backed up as encrypted OCI images in the separate private package `ghcr.io/imanpr33trai/pizzabi-rdp-state`. This is separate from the Ubuntu development image. See [state-image/README.md](state-image/README.md) for the age key setup, publish workflow, and manual export/recovery steps.
