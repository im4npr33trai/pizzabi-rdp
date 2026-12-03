# GHCR-Primary Remote Runner — Separate Implementation Plan

## Non-negotiable boundary

Implement the GHCR-backed runner as a **new, independent workflow**. Do not edit, rename, delete, or refactor:

`.github/workflows/arch-remote.yml`

The existing workflow remains the production fallback and must continue to work exactly as it does today. The new workflow is opt-in and independently dispatchable until it has passed the acceptance tests below.

Proposed new workflow:

`.github/workflows/ghcr-state-remote.yml`

## Goal

Run the Pizzabi remote development session on a fresh GitHub-hosted Ubuntu runner using:

- Development image: `ghcr.io/imanpr33trai/pizzabi-rdp`
- State image: `ghcr.io/imanpr33trai/pizzabi-rdp-state`
- Encryption: age
- Registry: private GHCR
- Runtime: disposable GitHub-hosted runner VM plus writable local Docker bind mounts
- Persistence: encrypted, immutable OCI state snapshots pushed to GHCR

GHCR is an image registry, not a live writable Docker volume. The new workflow must pull an encrypted snapshot, decrypt and restore it into writable runner-local directories, mount those directories into the development container, then create and publish a new encrypted snapshot before the job ends.

## Existing repository contracts to reuse

- Runner ID: `pizzabi-remote-01` from `.github/runner-persistence.json`
- Snapshot archives and exact filenames: `docker/ubuntu-remote/state-image/state_bundle.py`
- Encrypted OCI layout: `/state/manifest.json` and `/state/payload/<source-name>.age`
- Image Dockerfile: `docker/ubuntu-remote/state-image/Dockerfile`
- Local recovery: `docker/ubuntu-remote/state-image/restore-local.sh`
- Source verification: `state_bundle.py verify-source`
- Encrypted verification: `state_bundle.py verify-encrypted`

Before implementing, inspect the current publisher and verifier workflows and make sure the manifest fields and image layout match their actual output. Do not assume documentation is more current than executable code.

## Workflow inputs

The new workflow should support:

- `state_tag`: optional exact immutable state tag; default to `latest`
- `development_image_tag`: required immutable development image tag (prefer a verified `sha-...` tag)
- `session_timeout_minutes`: bounded session duration with a safe default
- `publish_state`: boolean, default true

Validate all tags against a strict OCI tag allowlist. Do not accept arbitrary image names or shell fragments as inputs.

## Required secrets and permissions

Required Actions secrets:

- `PIZZABI_STATE_AGE_IDENTITY`: private age identity
- `SSH_PUBLIC_KEY`: public SSH key for the remote user
- `TS_AUTHKEY`: Tailscale auth key

Use the job's `GITHUB_TOKEN` with the minimum permissions needed:

- `contents: read`
- `packages: read` for pulling private images
- `packages: write` only for the publish job/step that needs it

Do not print secrets, write them into the development image, include them in archives, or store them in the state image. Keep the GHCR state package private. Do not put the age private identity into Docker build context, image layers, artifacts, or workspace directories.

## Startup and restore sequence

1. Check out the selected repository branch.
2. Validate all workflow inputs and required secrets before making changes.
3. Create a private temporary directory and a cleanup trap.
4. Authenticate to GHCR with `GITHUB_TOKEN`.
5. Pull the selected state image.
6. Create (but do not run) a container from the state image and copy out `/state`.
7. Verify the encrypted manifest, runner ID, exact file allowlist, and every ciphertext SHA-256 digest.
8. Write the age identity to a mode-600 temporary file.
9. Decrypt all 15 payload files into a mode-700 staging directory.
10. Verify the original runner ID, source run ID, artifact name, checksums, archive integrity, and safe archive members.
11. Only after every archive validates, extract to fresh runner-local writable directories.
12. Remove the identity file and decrypted staging copies as soon as practical.
13. Pull the exact development image tag and verify its expected labels/digest.
14. Start the development container with the restored directories mounted at the same paths expected by the runner:
    - `/workspace`
    - `/home/remote/Projects`
    - `/home/remote/.omx`
    - `/home/remote/.omx-runs`
    - `/home/remote/.local/share/opencode`
    - `/home/remote/.config/opencode`
    - `/claude-data`
    - `/claude-json`
    - `/home/remote/.codex`
    - `/shell-state`
    - `/herdr-config`
    - `/home/remote/.herdr/worktrees`
    - `/cargo-home`

Do not use a Docker named volume as the persistence mechanism; it is local to the disposable host. The host directories are the writable session state and GHCR is the durable snapshot store.

## Development image compatibility

The currently published development image uses:

- Android SDK: `/opt/android-sdk`
- Rustup: `/opt/rustup`
- Cargo home: `/home/remote/.cargo`

Before rollout, verify the image's actual environment and installed tool paths. Do not run the old workflow's full apt/Rust/Android installation sequence inside the new container. Configure environment variables and symlinks only when required and avoid overwriting persisted Cargo data.

The existing image Dockerfile currently creates a `remote` user and installs SSH, but the new workflow must explicitly verify SSH daemon configuration, authorized_keys ownership/mode, required group memberships, and the expected listening port before declaring the session ready.

## Remote session

- Connect Tailscale using the existing repository's established secure configuration.
- Expose only the required SSH service.
- Configure SSH key authentication; disable password authentication and root login.
- Verify the Tailscale address and perform an actual SSH readiness check.
- Keep the session alive until timeout/cancellation or a clearly defined stop condition.
- Never print private keys, Tailscale auth keys, agent tokens, or decrypted state.

Do not add Android emulator/KVM flags unless the host actually exposes `/dev/kvm`. Keep host Docker socket exposure disabled unless explicitly required and reviewed.

## Snapshot and publication sequence

Run the shutdown/snapshot path even when the remote session fails, where safe:

1. Stop accepting new SSH sessions and stop agent processes cleanly.
2. Flush application/session writes and stop the development container.
3. Create the same 13 archive files and source manifest/checksum format expected by `state_bundle.py`.
4. Exclude runtime secrets and private age identity. Review every included path against an explicit allowlist.
5. Verify the complete plaintext snapshot before encryption.
6. Encrypt every archive, manifest and checksum file with the public age recipient.
7. Build the state OCI image containing ciphertext only.
8. Verify the encrypted manifest and ciphertext hashes.
9. Push a unique immutable tag: `run-<github-run-id>-attempt-<attempt>`.
10. Pull the immutable tag back and verify it before advancing `latest`.
11. Advance `latest` only after immutable publication and verification succeed.
12. Keep the previous known-good immutable tag available; never delete it as part of the same publication transaction.

Serialize state writers with GitHub Actions concurrency. A failed restore or publish must not destroy the previous `latest` image or the existing recovery source.

## Cleanup

Use `if: always()` cleanup steps and shell traps to:

- Stop and remove the development container.
- Remove temporary age identity files.
- Remove decrypted archives and temporary state directories.
- Remove temporary Docker credentials/config.
- Log out of GHCR.
- Leave no plaintext snapshot in an uploaded artifact or cache.

Ensure cleanup is safe if setup failed halfway through or the job was cancelled.

## Testing before production use

1. YAML validation and actionlint.
2. ShellCheck for embedded shell scripts.
3. Python unit tests for malformed manifests, wrong runner IDs, missing/duplicate payloads, bad hashes, corrupt archives, path traversal, absolute paths, symlink/hardlink traversal, and special files.
4. Missing/wrong age identity tests.
5. Private GHCR permission and missing-tag tests.
6. Restore rollback test: a failed restore leaves no partially extracted state and does not affect any previously published snapshot.
7. Session test: SSH reachable over Tailscale, development tools present, and mounted state writable.
8. Snapshot test: create representative files in every persistent mount and confirm they survive a new GitHub-hosted VM session.
9. Publication test: immutable tag pull-back verification passes before `latest` advances.
10. Failure/cancellation test: temporary secrets and plaintext state are removed.
11. Run at least two consecutive sessions using the new workflow and verify continuity.
12. Confirm the old `arch-remote.yml` still passes unchanged.

## Acceptance criteria

The new workflow is ready for opt-in use only when:

- A fresh hosted VM can restore the last verified snapshot from private GHCR without reading GitHub Actions artifacts or Google Drive.
- The development container uses the immutable, verified prebuilt image tag.
- Workspace, Projects, agent state, Herdr worktrees, shell state and Cargo data persist across separate hosted VMs.
- A successful session creates and verifies a new encrypted state image.
- Failed or interrupted runs cannot replace a known-good `latest`.
- No plaintext snapshot or private identity is uploaded or baked into an image.
- Local recovery with `restore-local.sh` remains functional.
- Two consecutive end-to-end sessions pass.

## Rollout and rollback

- Keep the new workflow manually dispatched and clearly labelled experimental until acceptance criteria pass.
- Do not modify `arch-remote.yml` to call the new workflow.
- Do not remove Google Drive or artifact persistence from the existing runner.
- Do not delete existing artifacts or state snapshots during migration.
- If the new workflow fails, stop using it and continue using the unchanged existing runner.
- Only after repeated successful tests should a separate change propose making the GHCR workflow the default.

## Deliverables

- New independent workflow: `.github/workflows/ghcr-state-remote.yml`
- Any new helper scripts under `docker/ubuntu-remote/state-image/`
- Automated tests for validation, restore, snapshot, encryption and publication
- Updated state-image documentation describing the new workflow and recovery
- A test report with actual workflow run links and immutable image digests

**Do not edit `.github/workflows/arch-remote.yml` at any stage of this implementation.**
