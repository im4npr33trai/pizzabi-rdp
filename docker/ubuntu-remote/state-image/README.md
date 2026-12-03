# Encrypted Runner State in GHCR

This is a separate OCI package for **encrypted runner snapshots**. It is not the Ubuntu development image and it is not a live Docker volume.

- Development image: `ghcr.io/imanpr33trai/pizzabi-rdp:ubuntu24.04`
- State package: `ghcr.io/imanpr33trai/pizzabi-rdp-state`

The publisher copies the already-verified runner artifact into an OCI image only after encrypting every archive with age. The image contains ciphertext, an unencrypted metadata manifest, and ciphertext hashes. It never contains the age private identity.

## One-time encryption setup

Generate the age identity on a trusted local machine:

```bash
mkdir -p ~/.config/age
chmod 700 ~/.config/age
age-keygen -o ~/.config/age/pizzabi-state-identity.txt
chmod 600 ~/.config/age/pizzabi-state-identity.txt
age-keygen -y ~/.config/age/pizzabi-state-identity.txt
```

The final command prints the public recipient beginning with `age1`. Configure these in **imanpr33trai/pizzabi-rdp → Settings → Secrets and variables → Actions**:

| Type | Name | Value |
|---|---|---|
| Variable | `PIZZABI_STATE_AGE_RECIPIENT` | The public `age1...` recipient |
| Secret | `PIZZABI_STATE_AGE_IDENTITY` | The complete contents of `pizzabi-state-identity.txt` |

Keep the private identity file offline or in a trusted password manager. Never commit it, upload it as an artifact, or paste it into an issue or workflow log. Losing this identity means the encrypted GHCR snapshots cannot be decrypted.

## Publishing

`.github/workflows/publish-runner-state.yml` automatically runs after a successful `arch-remote.yml` run on `Singh` **inside the primary repository**.

When the runner was launched from the fork, the event does not reach the primary repository. In that case, run **Actions → Publish Encrypted Runner State to GHCR → Run workflow** in the primary repository on branch `Singh`, set:
- `source_repository` to `im4npr33trai/pizzabi-rdp`
- `source_run_id` to the completed runner workflow run ID

Cross-repository publishing requires a `SOURCE_REPO_TOKEN` secret in the primary repository with read access to Actions artifacts in the fork. A fine-grained token needs Actions: read access to that repository. The workflow only accepts the primary repository or this configured fork as its source.

For a runner run from the primary repository, use `imanpr33trai/pizzabi-rdp` as the source repository. The workflow can also be dispatched manually with the source run ID to republish a previous snapshot.

The workflow:
1. Resolves the exact source run and runner-specific artifact.
2. Checks the source artifact name, runner ID, source run ID, complete archive set, and SHA-256 manifest.
3. Encrypts the 13 tar archives, the snapshot manifest, and the checksum file independently with age.
4. Validates every ciphertext hash.
5. Publishes an immutable tag such as `run-123456789-attempt-1`, then advances `latest` only after the immutable push succeeds.

The state image package must remain **Private**. Check the package settings after its first publication. Under the package's **Manage Actions access** settings, grant `imanpr33trai/pizzabi-rdp` **Admin** access. The publisher needs write access, the verification workflow needs read access, and the retention action needs Admin access to delete older versions. The publisher keeps the newest four package versions; if Admin access is missing, the snapshot still publishes but the retention step reports a warning. Do not make this package public: the source archives contain personal workspace data and agent authentication state, even though the GHCR copy is encrypted.

## Verifying / recovering

Run **Actions → Verify Encrypted Runner State from GHCR → Run workflow** on branch `Singh`. Choose `latest` or an immutable `run-...` tag.

The workflow pulls the selected image, verifies the encrypted payload hashes, decrypts the files temporarily on the GitHub-hosted runner, validates the original snapshot manifest and SHA-256 checksums, and then removes the decrypted temporary files. It does **not** upload plaintext state as an Actions artifact.

For an actual local recovery, use a trusted machine with Docker, age, Python 3, this repository checked out, and the age identity file created above. Create a GitHub token authorized to read this private GHCR package, then run:

```bash
read -rp "GitHub username: " GHCR_USERNAME
export GHCR_USERNAME
read -rsp "GHCR token with read:packages: " GHCR_TOKEN
echo
export GHCR_TOKEN

./docker/ubuntu-remote/state-image/restore-local.sh latest ./pizzabi-state-restore

unset GHCR_TOKEN
```

You can replace `latest` with an immutable tag such as `run-123456789-attempt-1`. The script pulls the encrypted OCI image, verifies its manifest and ciphertext hashes, decrypts all 13 archives plus the source manifest and checksum file into a new mode-700 directory, and verifies the original source checksums. It refuses to overwrite a non-empty output directory.

The recovered files are compressed tar archives; the script does not automatically extract them into your home directory or replace live state. Inspect the manifest and contents before restoring. Keep the resulting directory private: it contains agent credentials, sessions, shell history, workspace files and configuration. Do not upload it to a public repository or artifact.

## Current rollout boundary

The existing `.github/workflows/arch-remote.yml` has intentionally not been changed. It still restores from its current GitHub Artifact / Google Drive paths and continues uploading its existing artifact. This workflow therefore creates a verified, encrypted GHCR backup alongside the current persistence mechanism; it does not yet make GHCR the runner's automatic restore source.

Until that integration is approved, the existing runner workflow still uploads its original, unencrypted GitHub Actions artifact with its configured 30-day retention. GHCR encryption does not retroactively protect or remove that artifact.

**Important current exposure:** both `imanpr33trai/pizzabi-rdp` and `im4npr33trai/pizzabi-rdp` were confirmed public when this workflow was added. GitHub says anyone with read access to a repository can download its workflow artifacts. Because public repositories grant public read access, the existing unencrypted runner snapshot artifacts can be downloaded by other GitHub users while they remain available. Those snapshots contain agent authentication state, workspace files, histories and configuration. The GHCR publisher creates a separately encrypted copy; it does not make the original artifact private, and the original 30-day artifact remains in place.

The safest next step is to make the runner repository private, or explicitly approve a later change that encrypts the snapshot before it is uploaded and migrates restore away from the plaintext artifacts. Do not delete old artifacts until a verified replacement restore exists. No repository visibility or runner workflow settings were changed as part of this implementation.

The verification workflow decrypts only into the temporary GitHub-hosted runner and removes those files; for actual recovery, use `restore-local.sh` on a trusted machine. Automatic restore from GHCR can be integrated into the runner workflow in a later change, after you explicitly approve editing `arch-remote.yml`.
