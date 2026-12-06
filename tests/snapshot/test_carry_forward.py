#!/usr/bin/env python3
"""Isolated carry-forward integration tests; no runner persistence paths are touched."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESTORE = ROOT / ".github/scripts/restore-snapshot.sh"
CARRY = ROOT / ".github/scripts/carry_forward.py"
BUILD_MANIFEST = ROOT / ".github/scripts/build_manifest.py"


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def make_archive(path: Path, payload: bytes, malicious: bool = False) -> None:
    with tarfile.open(path, "w:gz") as archive:
        if malicious:
            info = tarfile.TarInfo("../x")
            info.size = len(payload)
            import io
            archive.addfile(info, io.BytesIO(payload))
        else:
            info = tarfile.TarInfo("payload.txt")
            info.size = len(payload)
            import io
            archive.addfile(info, io.BytesIO(payload))


def make_snapshot(root: Path, run_id: str, payload: bytes, *, generation=None,
                  original_run_id=None, malicious=False, artifact_name=None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "workspace.tar.gz"
    make_archive(archive, payload, malicious=malicious)
    manifest = {
        "artifact_name": artifact_name or f"artifact-{run_id}",
        "runner_id": "test-runner",
        "run_id": str(run_id),
        "run_number": str(run_id),
        "run_attempt": "1",
        "sha": "deadbeef",
        "ref": "refs/heads/test",
        "successful_archives": ["workspace"],
        "failed_archives": [],
    }
    if generation is not None:
        manifest["carried_forward"] = {
            "workspace": {
                "source": "drive",
                "source_run_id": str(run_id),
                "original_run_id": str(original_run_id),
                "generation": generation,
                "sha256": digest(archive),
            }
        }
    manifest_path = root / "snapshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    checksums = (
        f"{digest(manifest_path)}  snapshot-manifest.json\n"
        f"{digest(archive)}  workspace.tar.gz\n"
    )
    (root / "checksums.sha256").write_text(checksums, encoding="utf-8")
    return root


class CarryForwardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="snapshot-carry-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def restore_source(self, snapshot: Path, source: str, run_id: str) -> tuple[Path, Path, Path]:
        target = self.root / f"restored-{source}-{run_id}"
        summary = self.root / f"{source}-{run_id}-summary.txt"
        verified = self.root / f"{source}-{run_id}-verified.txt"
        result = subprocess.run(
            ["bash", str(RESTORE), str(snapshot), str(target), str(run_id),
             f"artifact-{run_id}", str(summary), str(verified)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(verified.read_text(encoding="utf-8").splitlines(), ["workspace"])
        self.assertIn(f"run_id={run_id}", summary.read_text(encoding="utf-8"))
        return snapshot, summary, verified

    def run_carry(self, current: Path, failed: str, *, drive=None, artifact=None,
                  max_generation=3, successful=None):
        current.mkdir(parents=True, exist_ok=True)
        success_file = current / "current-successful.txt"
        failed_file = current / "current-failed.txt"
        metadata_file = current / "carried-forward.json"
        success_file.write_text(
            "".join(f"{name}\n" for name in (successful or [])), encoding="utf-8"
        )
        failed_file.write_text(failed + "\n", encoding="utf-8")
        command = [
            "python3", str(CARRY),
            "--snapshot-dir", str(current),
            "--successful-file", str(success_file),
            "--failed-file", str(failed_file),
            "--carried-forward-file", str(metadata_file),
            "--restore-script", str(RESTORE),
            "--max-generation", str(max_generation),
        ]
        if drive:
            root, summary, verified = drive
            command += ["--drive-dir", str(root), "--drive-summary", str(summary),
                        "--drive-verified", str(verified)]
        if artifact:
            root, summary, verified = artifact
            command += ["--artifact-dir", str(root), "--artifact-summary", str(summary),
                        "--artifact-verified", str(verified)]
        result = subprocess.run(command, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        return success_file, failed_file, metadata, result.stdout + result.stderr

    def verified_source(self, snapshot: Path, source: str, run_id: str, *, exercise_restore=False):
        if exercise_restore:
            return self.restore_source(snapshot, source, run_id)
        summary = self.root / f"{source}-{run_id}-summary.txt"
        verified = self.root / f"{source}-{run_id}-verified.txt"
        summary.write_text(f"run_id={run_id}\nrestored=1\nskipped=0\n", encoding="utf-8")
        verified.write_text("workspace\n", encoding="utf-8")
        return snapshot, summary, verified

    def drive_source(self, run_id="10", payload=b"drive-value", *, exercise_restore=False, **kwargs):
        snapshot = make_snapshot(self.root / f"drive-source-{run_id}", run_id, payload, **kwargs)
        return self.verified_source(snapshot, "drive", run_id, exercise_restore=exercise_restore)

    def artifact_source(self, run_id="11", payload=b"artifact-value", *,
                        exercise_restore=False, **kwargs):
        snapshot = make_snapshot(self.root / f"artifact-source-{run_id}", run_id, payload, **kwargs)
        return self.verified_source(snapshot, "artifact", run_id, exercise_restore=exercise_restore)

    def test_01_drive_archive_is_carried_and_checksum_matches(self):
        drive = self.drive_source(exercise_restore=True)
        current = self.root / "run-100"
        success, failed, metadata, output = self.run_carry(
            current, "workspace (staging failed)", drive=drive
        )
        self.assertEqual(success.read_text().splitlines(), ["workspace"])
        self.assertEqual(failed.read_text().splitlines(),
                         ["workspace (staging failed) (carried forward)"])
        self.assertEqual(metadata["workspace"]["source"], "drive")
        self.assertEqual(metadata["workspace"]["source_run_id"], "10")
        self.assertEqual(metadata["workspace"]["original_run_id"], "10")
        self.assertEqual(metadata["workspace"]["generation"], 1)
        self.assertEqual(metadata["workspace"]["sha256"], digest(current / "workspace.tar.gz"))

        metadata_file = current / "carried-forward.json"
        subprocess.run(
            ["python3", str(BUILD_MANIFEST),
             "--dir", str(current),
             "--runner-id", "test-runner",
             "--run-id", "100",
             "--run-number", "100",
             "--run-attempt", "1",
             "--artifact-name", "artifact-100",
             "--sha", "deadbeef",
             "--ref", "refs/heads/test",
             "--ok", *success.read_text().splitlines(),
             "--failed", *failed.read_text().splitlines(),
             "--carried-forward-file", str(metadata_file)],
            check=True, text=True, capture_output=True,
        )
        manifest = json.loads((current / "snapshot-manifest.json").read_text())
        self.assertEqual(manifest["successful_archives"], ["workspace"])
        self.assertEqual(manifest["failed_archives"], [
            "workspace (staging failed) (carried forward)"
        ])
        self.assertEqual(
            manifest["carried_forward"]["workspace"]["sha256"],
            digest(current / "workspace.tar.gz"),
        )
        checksum_lines = (current / "checksums.sha256").read_text().splitlines()
        self.assertIn(
            f"{digest(current / 'workspace.tar.gz')}  workspace.tar.gz",
            checksum_lines,
        )
        self.assertIn("::warning::Carry-forward candidate for workspace copied", output)

    def test_02_artifact_archive_is_carried_when_drive_absent(self):
        artifact = self.artifact_source()
        _, _, metadata, _ = self.run_carry(
            self.root / "run-101", "workspace (time budget)", artifact=artifact
        )
        self.assertEqual(metadata["workspace"]["source"], "artifact")
        self.assertEqual(metadata["workspace"]["source_run_id"], "11")

    def test_03_newest_run_id_wins_when_both_sources_have_component(self):
        drive = self.drive_source("20", b"older-drive")
        artifact = self.artifact_source("21", b"newer-artifact")
        current = self.root / "run-102"
        _, _, metadata, _ = self.run_carry(
            current, "workspace (archive/validation failed)", drive=drive, artifact=artifact
        )
        self.assertEqual(metadata["workspace"]["source"], "artifact")
        self.assertEqual(metadata["workspace"]["source_run_id"], "21")
        with tarfile.open(current / "workspace.tar.gz", "r:gz") as archive:
            self.assertEqual(archive.extractfile("payload.txt").read(), b"newer-artifact")

    def test_04_bad_checksum_and_traversal_are_not_carried(self):
        for case in ("checksum", "traversal"):
            with self.subTest(case=case):
                snapshot = make_snapshot(
                    self.root / f"bad-{case}", "30", b"original-safe-payload"
                )
                source = self.restore_source(snapshot, "drive", "30")
                archive = snapshot / "workspace.tar.gz"
                if case == "checksum":
                    with archive.open("ab") as handle:
                        handle.write(b"tamper")
                else:
                    make_archive(self.root / "unsafe.tar.gz", b"unsafe", malicious=True)
                    archive.write_bytes((self.root / "unsafe.tar.gz").read_bytes())
                    checksum_lines = (snapshot / "checksums.sha256").read_text().splitlines()
                    checksum_lines = [
                        f"{digest(archive)}  workspace.tar.gz" if line.endswith("workspace.tar.gz") else line
                        for line in checksum_lines
                    ]
                    (snapshot / "checksums.sha256").write_text("\n".join(checksum_lines) + "\n")
                current = self.root / f"current-bad-{case}"
                success, failed, metadata, output = self.run_carry(
                    current, "workspace (staging failed)", drive=source
                )
                self.assertEqual(success.read_text().splitlines(), [])
                self.assertEqual(metadata, {})
                self.assertEqual(failed.read_text().splitlines(), ["workspace (staging failed)"])
                self.assertIn("failed re-verification", output)

    def test_05_missing_source_failure_is_not_eligible(self):
        drive = self.drive_source()
        _, failed, metadata, _ = self.run_carry(
            self.root / "run-105", "workspace (missing source)", drive=drive
        )
        self.assertEqual(metadata, {})
        self.assertEqual(failed.read_text().splitlines(), ["workspace (missing source)"])

    def test_06_generation_three_is_not_carried_and_warns(self):
        drive = self.drive_source("40", generation=3, original_run_id="7")
        _, failed, metadata, output = self.run_carry(
            self.root / "run-106", "workspace (time budget)", drive=drive
        )
        self.assertEqual(metadata, {})
        self.assertEqual(failed.read_text().splitlines(), ["workspace (time budget)"])
        self.assertIn("has not been refreshed for 3 runs", output)

    def test_07_currently_successful_component_ignores_previous_archive(self):
        drive = self.drive_source()
        current = self.root / "run-107"
        current.mkdir()
        (current / "workspace.tar.gz").write_bytes(b"current-success")
        success, failed, metadata, _ = self.run_carry(
            current, "workspace (staging failed)", drive=drive, successful=["workspace"]
        )
        self.assertEqual(success.read_text().splitlines(), ["workspace"])
        self.assertEqual(metadata, {})
        self.assertEqual((current / "workspace.tar.gz").read_bytes(), b"current-success")
        self.assertEqual(failed.read_text().splitlines(), ["workspace (staging failed)"])

    def test_08_repeated_carry_preserves_original_run_and_increments_generation(self):
        drive = self.drive_source("50", generation=2, original_run_id="9")
        _, _, metadata, _ = self.run_carry(
            self.root / "run-108", "workspace (staging failed)", drive=drive
        )
        self.assertEqual(metadata["workspace"]["original_run_id"], "9")
        self.assertEqual(metadata["workspace"]["generation"], 3)

    def test_09_no_restore_directories_is_a_noop(self):
        success, failed, metadata, output = self.run_carry(
            self.root / "run-109", "workspace (staging failed)"
        )
        self.assertEqual(success.read_text().splitlines(), [])
        self.assertEqual(failed.read_text().splitlines(), ["workspace (staging failed)"])
        self.assertEqual(metadata, {})
        self.assertIn("Carried forward: none", output)

    def test_10_carried_archive_is_in_manifest_and_restores(self):
        drive = self.drive_source("60", b"restored-carried-payload")
        current = self.root / "run-110"
        success, failed, _, _ = self.run_carry(
            current, "workspace (archive/validation failed)", drive=drive
        )
        carried_file = current / "carried-forward.json"
        subprocess.run(
            ["python3", str(BUILD_MANIFEST),
             "--dir", str(current),
             "--runner-id", "test-runner",
             "--run-id", "110",
             "--run-number", "110",
             "--run-attempt", "1",
             "--artifact-name", "artifact-110",
             "--sha", "deadbeef",
             "--ref", "refs/heads/test",
             "--ok", *success.read_text().splitlines(),
             "--failed", *failed.read_text().splitlines(),
             "--carried-forward-file", str(carried_file)],
            check=True, text=True, capture_output=True,
        )
        manifest = json.loads((current / "snapshot-manifest.json").read_text())
        self.assertIn("workspace", manifest["successful_archives"])
        self.assertEqual(manifest["failed_archives"], [
            "workspace (archive/validation failed) (carried forward)"
        ])
        self.assertEqual(manifest["carried_forward"]["workspace"]["source_run_id"], "60")
        self.assertEqual(
            (current / "checksums.sha256").read_text().splitlines()[1].split()[0],
            digest(current / "workspace.tar.gz"),
        )
        target = self.root / "final-target"
        summary = self.root / "final-summary.txt"
        verified = self.root / "final-verified.txt"
        restored = subprocess.run(
            ["bash", str(RESTORE), str(current), str(target), "110", "artifact-110",
             str(summary), str(verified)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        payload = target / "remote-workspace/payload.txt"
        self.assertEqual(payload.read_bytes(), b"restored-carried-payload")
        self.assertEqual(verified.read_text().splitlines(), ["workspace"])

    def test_11_same_run_artifact_does_not_replace_drive_restored_component(self):
        artifact = make_snapshot(self.root / "artifact-skip", "70", b"artifact-must-not-win")
        target = self.root / "partial-target"
        drive_workspace = target / "remote-workspace"
        drive_workspace.mkdir(parents=True)
        (drive_workspace / "payload.txt").write_bytes(b"already-restored-from-drive")
        skip_file = self.root / "drive-restored-list.txt"
        skip_file.write_text("workspace\n", encoding="utf-8")
        summary = self.root / "artifact-skip-summary.txt"
        verified = self.root / "artifact-skip-verified.txt"
        result = subprocess.run(
            ["bash", str(RESTORE), str(artifact), str(target), "70", "artifact-70",
             str(summary), str(verified), str(skip_file)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((drive_workspace / "payload.txt").read_bytes(),
                         b"already-restored-from-drive")
        self.assertEqual(verified.read_text(encoding="utf-8"), "\n")


    def test_12_manifest_revalidation_removes_a_failed_carry_claim(self):
        drive = self.drive_source("80", b"carry-before-final-validation")
        current = self.root / "run-111"
        success, failed, metadata, _ = self.run_carry(
            current, "workspace (staging failed)", drive=drive
        )
        projects = current / "projects.tar.gz"
        make_archive(projects, b"independent-success")
        success.write_text("workspace\nprojects\n", encoding="utf-8")
        metadata_file = current / "carried-forward.json"
        metadata_file.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

        # Simulate a late corruption between carry-forward and manifest generation.
        (current / "workspace.tar.gz").write_bytes(b"not-a-tar-archive")
        result = subprocess.run(
            ["python3", str(BUILD_MANIFEST),
             "--dir", str(current),
             "--runner-id", "test-runner",
             "--run-id", "111",
             "--run-number", "111",
             "--run-attempt", "1",
             "--artifact-name", "artifact-111",
             "--sha", "deadbeef",
             "--ref", "refs/heads/test",
             "--ok", "workspace", "projects",
             "--failed", *failed.read_text().splitlines(),
             "--carried-forward-file", str(metadata_file)],
            check=True, text=True, capture_output=True,
        )
        manifest = json.loads((current / "snapshot-manifest.json").read_text())
        self.assertEqual(manifest["successful_archives"], ["projects"])
        self.assertEqual(manifest["carried_forward"], {})
        self.assertIn("workspace (staging failed)", manifest["failed_archives"])
        self.assertIn("workspace (manifest revalidation failed)", manifest["failed_archives"])
        self.assertNotIn(" (carried forward)", " ".join(manifest["failed_archives"]))
        self.assertFalse((current / "workspace.tar.gz").exists())


    def test_13_rejected_only_carry_returns_no_snapshot_status(self):
        drive = self.drive_source("90", b"carry-before-no-empty-snapshot")
        current = self.root / "run-112"
        success, failed, metadata, _ = self.run_carry(
            current, "workspace (time budget)", drive=drive
        )
        # Keep the replacement archive readable but make its hash disagree with
        # the verified carry metadata, so final manifest validation rejects it.
        make_archive(current / "workspace.tar.gz", b"changed-after-carry")
        metadata_file = current / "carried-forward.json"
        metadata_file.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        result = subprocess.run(
            ["python3", str(BUILD_MANIFEST),
             "--dir", str(current),
             "--runner-id", "test-runner",
             "--run-id", "112",
             "--run-number", "112",
             "--run-attempt", "1",
             "--artifact-name", "artifact-112",
             "--sha", "deadbeef",
             "--ref", "refs/heads/test",
             "--ok", *success.read_text().splitlines(),
             "--failed", *failed.read_text().splitlines(),
             "--carried-forward-file", str(metadata_file)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("no valid archive", result.stderr.lower())
        self.assertFalse((current / "snapshot-manifest.json").exists())
        self.assertFalse((current / "workspace.tar.gz").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
