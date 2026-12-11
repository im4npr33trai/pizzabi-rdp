#!/usr/bin/env python3
"""Synthetic integration test for the workflow's verified artifact carry-forward path."""
from __future__ import annotations

import hashlib
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESTORE = ROOT / ".github/scripts/restore-snapshot.sh"
CARRY = ROOT / ".github/scripts/carry_forward.py"
PRESERVE = ROOT / ".github/scripts/preserve_restore_source.py"
BUILD_MANIFEST = ROOT / ".github/scripts/build_manifest.py"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def add_archive(path: Path, payload: bytes) -> None:
    import io
    with tarfile.open(path, "w:gz") as archive:
        entry = tarfile.TarInfo("session-payload.txt")
        entry.size = len(payload)
        archive.addfile(entry, io.BytesIO(payload))


def make_artifact(root: Path, run_id: str) -> Path:
    root.mkdir(parents=True)
    payloads = {
        "workspace": b"verified workspace session",
        "opencode-data": b"verified OpenCode session database fixture",
    }
    for component, payload in payloads.items():
        add_archive(root / f"{component}.tar.gz", payload)

    manifest = {
        "artifact_name": f"artifact-{run_id}",
        "runner_id": "synthetic-canary",
        "run_id": str(run_id),
        "run_number": str(run_id),
        "run_attempt": "1",
        "sha": "synthetic",
        "ref": "refs/heads/synthetic-canary",
        "created_at": "2026-12-07T00:00:00Z",
        "successful_archives": sorted(payloads),
        "failed_archives": [],
        "carried_forward": {},
    }
    manifest_path = root / "snapshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    files = [manifest_path, *(root / f"{name}.tar.gz" for name in payloads)]
    (root / "checksums.sha256").write_text(
        "".join(f"{digest(path)}  {path.name}\n" for path in files), encoding="utf-8"
    )
    return root


class RestoreSourceFlowTests(unittest.TestCase):
    def test_selected_restore_source_carries_workspace_and_opencode_data(self):
        with tempfile.TemporaryDirectory(prefix="synthetic-restore-source-") as temp:
            root = Path(temp)
            attempt = root / "restore-attempt-1"
            make_artifact(attempt, "501")

            # This is the same restore helper and summary/verified-list contract
            # used by the workflow, with only synthetic archive bytes and paths.
            first_target = root / "first-restore-target"
            summary = root / "artifact-restore-summary.txt"
            verified = root / "artifact-restore-verified.txt"
            restored = subprocess.run(
                ["bash", str(RESTORE), str(attempt), str(first_target), "501",
                 "artifact-501", str(summary), str(verified)],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
            self.assertEqual(
                set(verified.read_text(encoding="utf-8").splitlines()),
                {"workspace", "opencode-data"},
            )
            self.assertIn("run_id=501", summary.read_text(encoding="utf-8"))

            preserved = subprocess.run(
                ["python3", str(PRESERVE), "--source", str(attempt), "--temp-root", temp],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(preserved.returncode, 0, preserved.stdout + preserved.stderr)
            source_dir = Path(
                next(line.split("=", 1)[1] for line in preserved.stdout.splitlines()
                     if line.startswith("restore_source_dir="))
            )
            self.assertEqual(source_dir, root / "workspace-restore" / "selected")
            self.assertTrue((source_dir / "snapshot-manifest.json").is_file())
            self.assertTrue((source_dir / "workspace.tar.gz").is_file())
            self.assertTrue((source_dir / "opencode-data.tar.gz").is_file())
            self.assertFalse(attempt.exists())

            current = root / "current-snapshot"
            current.mkdir()
            success = current / "successful.txt"
            failed = current / "failed.txt"
            carried = current / "carried-forward.json"
            success.write_text("", encoding="utf-8")
            failed.write_text(
                "workspace (archive/validation failed)\n"
                "opencode-data (archive/validation failed)\n",
                encoding="utf-8",
            )
            carry = subprocess.run(
                ["python3", str(CARRY),
                 "--snapshot-dir", str(current),
                 "--successful-file", str(success),
                 "--failed-file", str(failed),
                 "--carried-forward-file", str(carried),
                 "--restore-script", str(RESTORE),
                 "--artifact-dir", str(source_dir),
                 "--artifact-summary", str(summary),
                 "--artifact-verified", str(verified)],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(carry.returncode, 0, carry.stdout + carry.stderr)
            self.assertEqual(set(success.read_text().splitlines()), {"workspace", "opencode-data"})
            metadata = json.loads(carried.read_text(encoding="utf-8"))
            self.assertEqual(set(metadata), {"workspace", "opencode-data"})
            self.assertTrue(all(item["source"] == "artifact" for item in metadata.values()))

            manifest_result = subprocess.run(
                ["python3", str(BUILD_MANIFEST),
                 "--dir", str(current),
                 "--runner-id", "synthetic-canary",
                 "--run-id", "502",
                 "--run-number", "502",
                 "--run-attempt", "1",
                 "--artifact-name", "artifact-502",
                 "--sha", "synthetic",
                 "--ref", "refs/heads/synthetic-canary",
                 "--ok", "workspace", "opencode-data",
                 "--failed", *failed.read_text(encoding="utf-8").splitlines(),
                 "--carried-forward-file", str(carried)],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(manifest_result.returncode, 0,
                             manifest_result.stdout + manifest_result.stderr)
            manifest = json.loads((current / "snapshot-manifest.json").read_text())
            self.assertEqual(set(manifest["successful_archives"]), {"workspace", "opencode-data"})
            self.assertEqual(set(manifest["carried_forward"]), {"workspace", "opencode-data"})

            successor_target = root / "successor-target"
            successor_summary = root / "successor-summary.txt"
            successor_verified = root / "successor-verified.txt"
            successor_restore = subprocess.run(
                ["bash", str(RESTORE), str(current), str(successor_target), "502",
                 "artifact-502", str(successor_summary), str(successor_verified)],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(successor_restore.returncode, 0,
                             successor_restore.stdout + successor_restore.stderr)
            self.assertEqual(
                (successor_target / "remote-workspace/session-payload.txt").read_bytes(),
                b"verified workspace session",
            )
            self.assertEqual(
                (successor_target / "remote-opencode-data/session-payload.txt").read_bytes(),
                b"verified OpenCode session database fixture",
            )

    def test_preserve_refuses_to_overwrite_existing_selected_source(self):
        with tempfile.TemporaryDirectory(prefix="synthetic-restore-no-overwrite-") as temp:
            root = Path(temp)
            attempt = root / "restore-attempt-1"
            make_artifact(attempt, "601")
            selected = root / "workspace-restore" / "selected"
            selected.mkdir(parents=True)
            marker = selected / "owner-marker.txt"
            marker.write_text("do not replace", encoding="utf-8")
            result = subprocess.run(
                ["python3", str(PRESERVE), "--source", str(attempt), "--temp-root", temp],
                text=True, capture_output=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(encoding="utf-8"), "do not replace")
            self.assertTrue(attempt.is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
