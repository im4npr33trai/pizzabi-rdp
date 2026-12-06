# Snapshot carry-forward tests

These tests create isolated archives and temporary restore roots. They do not use
runner persistence directories, Google Drive, GitHub Actions artifacts, or real
credentials.

Run from the repository root:

```bash
python3 -m unittest discover -s tests/snapshot -v
```

Run syntax checks for the snapshot shell scripts:

```bash
bash -n .github/scripts/restore-snapshot.sh
bash -n .github/scripts/quiesce-writers.sh
```

Compile all snapshot Python helpers and tests:

```bash
python3 -m py_compile \
  .github/scripts/audit_archive.py \
  .github/scripts/build_manifest.py \
  .github/scripts/carry_forward.py \
  tests/snapshot/test_carry_forward.py
```

The suite covers Drive and artifact sources, newest-run selection, checksum and
archive-path rejection, missing-source exclusions, generation limits and
inheritance, successful-current-archive precedence, empty restore sources,
manifest/checksum publication, round-trip restore, and avoiding replacement of
components already restored from the matching Drive snapshot.

Optional repository variables:

- `CARRY_FORWARD_MAX_GENERATION` (default: `3`) caps repeated carry-forward.
- `CARRY_FORWARD_BUDGET_SECONDS` (default: `120`) caps total carry-forward work
  within the snapshot step.
