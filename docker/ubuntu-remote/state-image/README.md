# Encrypted Runner State in GHCR

This is a separate OCI package for **encrypted runner snapshots**. It is not the Ubuntu development image and it is not a live Docker volume.

- Development image: `ghcr.io/imanpr33trai/pizzabi-rdp:ubuntu24.04`
- State package: `ghcr.io/imanpr33trai/pizzabi-rdp-state`

The publisher encrypts every snapshot archive with age before building the OCI image. GHCR stores immutable image versions; it does not supply a writable volume that persists between GitHub-hosted runner VMs.

## Encryption setup

Generate an age identity on a trusted local machine:

```bash
mkdir -p ~/.config/age
chmod 700 ~/.config/age
age-keygen -o ~/.config/age/pizzabi-state-identity.txt
chmod 600 ~/.config/age/pizzabi-state-identity.txt
age-keygen -y ~/.config/age/pizzabi-state-identity.txt
```

Configure in **imanpr33trai/pizzabi-rdp → Settings → Secrets and variables → Actions**:

| Type | Name | Value |
|---|---|---|
| Variable | `PIZZABI_STATE_AGE_RECIPIENT` | Public `age1...` recipient |
| Secret | `PIZZABI_STATE_AGE_IDENTITY` | Complete private identity file |

Keep the private identity offline or in a password manager. Never commit it, upload it as an artifact, or print it in logs. Losing it means the encrypted snapshots cannot be decrypted.

## Publish

`.github/workflows/publish-runner-state.yml` runs after a successful runner workflow in the primary repository on `Singh`. For a run from the fork, manually dispatch this workflow in the primary repository and provide the fork name and completed run ID. Cross-repository publishing needs `SOURCE_REPO_TOKEN` with Actions read access to the fork.

The workflow validates the source artifact and checksums, encrypts all 13 archives plus manifest/checksum files, verifies ciphertext hashes, pushes an immutable `run-<id>-attempt-<n>` tag, then advances `latest` only after the immutable push succeeds.

Keep this package **Private**. Under its **Manage Actions access** settings, grant `imanpr33trai/pizzabi-rdp` the package permissions required to publish, read and apply retention (Admin is currently required by the retention action). Never make this package public: the snapshot includes private workspace data and agent authentication/session state.

## Verify and recover

Run **Actions → Verify Encrypted Runner State from GHCR** on `Singh`, choosing `latest` or an immutable tag. This verifies ciphertext, decrypts in the temporary runner, and validates source checksums. It does not publish plaintext artifacts.

For local recovery, use a trusted machine with Docker, age, Python 3, this repository checked out, and the age identity file:

```bash
read -rp "GitHub username: " GHCR_USERNAME
export GHCR_USERNAME
read -rsp "GHCR token with read:packages: " GHCR_TOKEN
echo
export GHCR_TOKEN

./docker/ubuntu-remote/state-image/restore-local.sh latest ./pizzabi-state-restore

unset GHCR_TOKEN
```

The script verifies the OCI manifest/ciphertext, decrypts into a new mode-700 directory, validates source checksums, and rejects unsafe archive paths and special files. It refuses to overwrite an existing output directory. It does **not** extract archives into a home directory or replace live state. Inspect archives before restoring.

## Current rollout boundary

The current `.github/workflows/arch-remote.yml` remains unchanged. It still restores from its existing GitHub Artifact / Google Drive mechanism and uploads its existing artifact. GHCR is currently a separate encrypted backup—not yet the automatic restore source. The runner also still starts `ubuntu:24.04`; the published development image is not yet selected by the runner.

**Important exposure:** the repository and its fork are public. Existing unencrypted GitHub Actions snapshot artifacts may therefore be downloadable by anyone with repository read access while retained. GHCR encryption does not protect or remove those originals. The runner snapshot includes agent auth state, workspace files, histories and configuration. Treat old snapshots as exposed: rotate/revoke credentials that may have been stored in them. Consider making the runner repositories private and do not delete existing recovery data until a verified encrypted restore path has been exercised.

Automatic GHCR restore, switching the runner to the prebuilt Ubuntu image, and disabling plaintext artifact publication require a separate deliberate change to `arch-remote.yml`.