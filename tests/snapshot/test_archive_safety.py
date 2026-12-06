#!/usr/bin/env python3
"""Security and compatibility tests for snapshot archive handling."""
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


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def add_file(archive, name: str, payload: bytes = b"payload"):
    import io
    info = tarfile.TarInfo(name)
    info.size = len(payload)
    archive.addfile(info, io.BytesIO(payload))


def make_archive(path: Path, entries):
    with tarfile.open(path, "w:gz") as archive:
        for kind, name, value in entries:
            if kind == "file":
                add_file(archive, name, value)
            elif kind == "symlink":
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = value
                archive.addfile(info)
            elif kind == "hardlink":
                info = tarfile.TarInfo(name)
                info.type = tarfile.LNKTYPE
                info.linkname = value
                archive.addfile(info)
            elif kind == "fifo":
                info = tarfile.TarInfo(name)
                info.type = tarfile.FIFOTYPE
                archive.addfile(info)


class ArchiveSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="snapshot-safety-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def validate(self, entries, destination=None):
        import sys
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        from archive_safety import validate_archive
        archive = self.root / "fixture.tar.gz"
        make_archive(archive, entries)
        return validate_archive(archive, destination)

    def test_absolute_symlink_is_allowed_and_preserved(self):
        destination = self.root / "extract"
        _, absolute_count = self.validate([
            ("file", "payload.txt", b"ok"),
            ("symlink", "absolute-link", "/var/lib/example"),
            ("symlink", "relative-link", "../outside"),
        ], destination)
        self.assertEqual(absolute_count, 1)
        self.assertTrue((destination / "absolute-link").is_symlink())
        self.assertEqual((destination / "absolute-link").readlink(), Path("/var/lib/example"))
        self.assertEqual((destination / "relative-link").readlink(), Path("../outside"))

    def test_symlink_parent_traversal_is_rejected_before_extraction(self):
        destination = self.root / "extract"
        outside = self.root / "outside"
        with self.assertRaises(ValueError):
            self.validate([
                ("symlink", "a", str(outside)),
                ("file", "a/evil", b"must-not-write"),
            ], destination)
        self.assertFalse((outside / "evil").exists())
        self.assertFalse((destination / "a").exists())

    def test_duplicate_members_are_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([
                ("file", "duplicate.txt", b"first"),
                ("file", "duplicate.txt", b"second"),
            ])

    def test_destination_symlink_parent_is_rejected(self):
        destination = self.root / "extract"
        destination.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        (destination / "a").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.validate([("file", "a/evil", b"must-not-write")], destination)
        self.assertFalse((outside / "evil").exists())

    def test_absolute_member_is_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([("file", "/tmp/escape", b"x")])

    def test_parent_traversal_member_is_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([("file", "safe/../escape", b"x")])

    def test_external_hardlink_is_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([("hardlink", "link", "../../etc/passwd")])

    def test_fifo_is_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([("fifo", "named-pipe", "")])

    def test_legacy_manifest_derives_archives_from_checksums(self):
        snapshot = self.root / "legacy"
        snapshot.mkdir()
        archive = snapshot / "workspace.tar.gz"
        make_archive(archive, [("file", "payload.txt", b"legacy")])
        manifest = {
            "artifact_name": "legacy-artifact",
            "runner_id": "pizzabi-remote-01",
            "run_id": "47467788256",
            "run_number": "55",
            "run_attempt": "1",
            "sha": "e6021a47e9a6dbaab498c4d11e171c39650ccd17",
            "ref": "refs/heads/Singh",
            "created_at": "2026-12-05T08:10:03Z",
        }
        manifest_path = snapshot / "snapshot-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (snapshot / "checksums.sha256").write_text(
            f"{digest(manifest_path)}  snapshot-manifest.json\n"
            f"{digest(archive)}  workspace.tar.gz\n",
            encoding="utf-8",
        )
        target = self.root / "target"
        summary = self.root / "summary.txt"
        verified = self.root / "verified.txt"
        result = subprocess.run(
            ["bash", str(RESTORE), str(snapshot), str(target), "47467788256",
             "legacy-artifact", str(summary), str(verified)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((target / "remote-workspace/payload.txt").read_bytes(), b"legacy")
        self.assertEqual(verified.read_text().splitlines(), ["workspace"])

    def test_verified_legacy_archive_can_be_carried_with_provenance(self):
        snapshot = self.root / "legacy-carry"
        snapshot.mkdir()
        archive = snapshot / "workspace.tar.gz"
        make_archive(archive, [("file", "payload.txt", b"legacy-carry")])
        manifest = {
            "artifact_name": "legacy-carry-artifact",
            "runner_id": "pizzabi-remote-01",
            "run_id": "47467788256",
            "run_number": "55",
            "run_attempt": "1",
            "sha": "e6021a47e9a6dbaab498c4d11e171c39650ccd17",
            "ref": "refs/heads/Singh",
            "created_at": "2026-12-05T08:10:03Z",
        }
        manifest_path = snapshot / "snapshot-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (snapshot / "checksums.sha256").write_text(
            f"{digest(manifest_path)}  snapshot-manifest.json\n"
            f"{digest(archive)}  workspace.tar.gz\n",
            encoding="utf-8",
        )
        target = self.root / "legacy-source-target"
        summary = self.root / "legacy-source-summary.txt"
        verified = self.root / "legacy-source-verified.txt"
        restored = subprocess.run(
            ["bash", str(RESTORE), str(snapshot), str(target), "47467788256",
             "legacy-carry-artifact", str(summary), str(verified)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)

        current = self.root / "current"
        current.mkdir()
        metadata_file = current / "carried-forward.json"
        (current / "successful.txt").write_text("", encoding="utf-8")
        (current / "failed.txt").write_text("workspace (staging failed)\n", encoding="utf-8")
        carried = subprocess.run(
            ["python3", str(ROOT / ".github/scripts/carry_forward.py"),
             "--snapshot-dir", str(current),
             "--successful-file", str(current / "successful.txt"),
             "--failed-file", str(current / "failed.txt"),
             "--carried-forward-file", str(metadata_file),
             "--restore-script", str(RESTORE),
             "--artifact-dir", str(snapshot),
             "--artifact-summary", str(summary),
             "--artifact-verified", str(verified)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(carried.returncode, 0, carried.stdout + carried.stderr)
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        self.assertIs(metadata["workspace"]["legacy_source"], True)
        self.assertEqual((current / "workspace.tar.gz").read_bytes(), archive.read_bytes())

    def test_failed_archive_restore_preserves_existing_component_state(self):
        snapshot = self.root / "unsafe-snapshot"
        snapshot.mkdir()
        archive = snapshot / "workspace.tar.gz"
        make_archive(archive, [
            ("symlink", "a", str(self.root / "outside")),
            ("file", "a/evil", b"must-not-write"),
        ])
        manifest = {
            "artifact_name": "unsafe-artifact",
            "runner_id": "runner",
            "run_id": "7",
            "run_number": "7",
            "run_attempt": "1",
            "sha": "deadbeef",
            "ref": "refs/heads/main",
            "created_at": "2026-01-01T00:00:00Z",
            "successful_archives": ["workspace"],
            "failed_archives": [],
            "carried_forward": {},
        }
        manifest_path = snapshot / "snapshot-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (snapshot / "checksums.sha256").write_text(
            f"{digest(manifest_path)}  snapshot-manifest.json\n"
            f"{digest(archive)}  workspace.tar.gz\n",
            encoding="utf-8",
        )
        target = self.root / "target"
        existing = target / "remote-workspace"
        existing.mkdir(parents=True)
        (existing / "keep.txt").write_text("preserve-me", encoding="utf-8")
        result = subprocess.run(
            ["bash", str(RESTORE), str(snapshot), str(target), "7",
             "unsafe-artifact", str(self.root / "summary"), str(self.root / "verified")],
            text=True, capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((existing / "keep.txt").read_text(encoding="utf-8"), "preserve-me")
        self.assertFalse((self.root / "outside/evil").exists())
        self.assertEqual(list(target.glob(".restore-workspace.*")), [])

    def test_malformed_current_manifest_does_not_fall_back_to_legacy(self):
        snapshot = self.root / "malformed"
        snapshot.mkdir()
        archive = snapshot / "workspace.tar.gz"
        make_archive(archive, [("file", "payload.txt", b"x")])
        manifest = {
            "artifact_name": "current",
            "runner_id": "runner",
            "run_id": "1",
            "run_number": "1",
            "run_attempt": "1",
            "sha": "deadbeef",
            "ref": "refs/heads/main",
            "created_at": "2026-01-01T00:00:00Z",
            "failed_archives": [],
        }
        manifest_path = snapshot / "snapshot-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (snapshot / "checksums.sha256").write_text(
            f"{digest(manifest_path)}  snapshot-manifest.json\n"
            f"{digest(archive)}  workspace.tar.gz\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["bash", str(RESTORE), str(snapshot), str(self.root / "target"), "1",
             "current", str(self.root / "summary"), str(self.root / "verified")],
            text=True, capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "target/remote-workspace").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
