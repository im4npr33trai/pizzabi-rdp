#!/usr/bin/env python3
"""Isolated component-scoped Hermes snapshot and restore regression tests."""
from __future__ import annotations

import hashlib
import os
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github/scripts"
RESTORE = SCRIPTS / "restore-snapshot.sh"
CARRY = SCRIPTS / "carry_forward.py"
BUILD_MANIFEST = SCRIPTS / "build_manifest.py"
EXCLUSIONS = SCRIPTS / "snapshot-exclusions.txt"
AUDIT = SCRIPTS / "audit_archive.py"


def make_archive(path: Path, members):
    with tarfile.open(path, "w:gz") as archive:
        for name, value in members:
            info = tarfile.TarInfo(name)
            info.size = len(value)
            archive.addfile(info, io.BytesIO(value))


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def snapshot(root: Path, run_id="42"):
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "hermes-data.tar.gz"
    make_archive(archive, [
        ("config.yaml", b"restored-config"),
        ("sessions/session.json", b"restored-session"),
        ("hermes-agent/old.py", b"legacy-code"),
    ])
    manifest = {
        "artifact_name": f"artifact-{run_id}",
        "runner_id": "runner",
        "run_id": run_id,
        "run_number": run_id,
        "run_attempt": "1",
        "sha": "deadbeef",
        "ref": "refs/heads/Singh",
        "created_at": "2026-12-07T00:00:00Z",
        "successful_archives": ["hermes-data"],
        "failed_archives": [],
        "carried_forward": {},
    }
    manifest_path = root / "snapshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (root / "checksums.sha256").write_text(
        f"{digest(manifest_path)}  snapshot-manifest.json\n"
        f"{digest(archive)}  hermes-data.tar.gz\n",
        encoding="utf-8",
    )
    return root


def legacy_snapshot(root: Path, run_id="45"):
    """Create an older manifest-format Hermes archive containing hermes-agent."""
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "hermes-data.tar.gz"
    make_archive(archive, [
        ("config.yaml", b"legacy-config"),
        ("memories/README.md", b"legacy-memory"),
        ("hermes-agent/old.py", b"legacy-checkout"),
    ])
    manifest = {
        "artifact_name": f"legacy-artifact-{run_id}",
        "runner_id": "runner",
        "run_id": run_id,
        "run_number": run_id,
        "run_attempt": "1",
        "sha": "deadbeef",
        "ref": "refs/heads/Singh",
        "created_at": "2026-12-01T00:00:00Z",
    }
    manifest_path = root / "snapshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (root / "checksums.sha256").write_text(
        f"{digest(manifest_path)}  snapshot-manifest.json\n"
        f"{digest(archive)}  hermes-data.tar.gz\n",
        encoding="utf-8",
    )
    return root


class HermesPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="hermes-snapshot-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def run_audit(self, source: Path, archive: Path):
        return subprocess.run(
            ["python3", str(AUDIT), "--source", str(source),
             "--archive", str(archive), "--exclusions", str(EXCLUSIONS),
             "--component", "hermes-data"],
            text=True, capture_output=True, check=False,
        )

    def test_exclusion_is_component_root_anchored_and_shared_by_stage_tar_audit(self):
        source = self.root / "source"
        (source / "hermes-agent").mkdir(parents=True)
        (source / "nested" / "hermes-agent").mkdir(parents=True)
        (source / "hermes-agent" / "code.py").write_text("reproducible", encoding="utf-8")
        (source / "nested" / "hermes-agent" / "keep.py").write_text("user file", encoding="utf-8")
        (source / "config.yaml").write_text("keep", encoding="utf-8")

        rsync_args = subprocess.run(
            ["python3", str(AUDIT), "--exclusions", str(EXCLUSIONS),
             "--component", "hermes-data", "--print-rsync-args"],
            text=True, capture_output=True, check=True,
        ).stdout.splitlines()
        staged = self.root / "staged"
        staged.mkdir()
        subprocess.run(["rsync", "-a", *rsync_args, str(source) + "/", str(staged) + "/"], check=True)
        self.assertFalse((staged / "hermes-agent").exists())
        self.assertTrue((staged / "nested" / "hermes-agent" / "keep.py").exists())

        tar_args = subprocess.run(
            ["python3", str(AUDIT), "--exclusions", str(EXCLUSIONS),
             "--component", "hermes-data", "--print-tar-args"],
            text=True, capture_output=True, check=True,
        ).stdout.splitlines()
        archive = self.root / "hermes.tar.gz"
        subprocess.run(
            ["tar", *tar_args, "-czf", str(archive), "-C", str(staged), "."],
            check=True,
        )
        audited = self.run_audit(staged, archive)
        self.assertEqual(audited.returncode, 0, audited.stdout + audited.stderr)

        with tarfile.open(archive, "r:gz") as handle:
            names = handle.getnames()
        self.assertFalse(any(name == "./hermes-agent" or name.startswith("./hermes-agent/") for name in names))
        self.assertTrue(any("nested/hermes-agent/keep.py" in name for name in names))

    def test_restore_replaces_state_but_preserves_prepared_agent_checkout(self):
        source = snapshot(self.root / "snapshot")
        target = self.root / "target"
        hermes = target / "remote-hermes-data"
        (hermes / "hermes-agent").mkdir(parents=True)
        (hermes / "hermes-agent" / "prepared.py").write_text("prepared", encoding="utf-8")
        (hermes / "stale.txt").write_text("replace-me", encoding="utf-8")

        result = subprocess.run(
            ["bash", str(RESTORE), str(source), str(target), "42", "artifact-42",
             str(self.root / "summary"), str(self.root / "verified")],
            env={**os.environ, "RUNNER_ENABLE_HERMES_EXCLUSION": "true"},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((hermes / "config.yaml").read_bytes(), b"restored-config")
        self.assertEqual((hermes / "sessions/session.json").read_bytes(), b"restored-session")
        self.assertEqual((hermes / "hermes-agent/prepared.py").read_text(), "prepared")
        self.assertFalse((hermes / "hermes-agent/old.py").exists())
        self.assertFalse((hermes / "stale.txt").exists())

    def test_old_archive_skips_hermes_agent_without_a_prepared_checkout(self):
        source = snapshot(self.root / "old-snapshot", "43")
        target = self.root / "old-target"
        result = subprocess.run(
            ["bash", str(RESTORE), str(source), str(target), "43", "artifact-43",
             str(self.root / "old-summary"), str(self.root / "old-verified")],
            env={**os.environ, "RUNNER_ENABLE_HERMES_EXCLUSION": "true"},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        hermes = target / "remote-hermes-data"
        self.assertTrue((hermes / "config.yaml").exists())
        self.assertTrue((hermes / "sessions/session.json").exists())
        self.assertFalse((hermes / "hermes-agent").exists())

    def test_legacy_archive_restores_checkout_when_exclusion_is_disabled(self):
        source = legacy_snapshot(self.root / "legacy-default-off", "47")
        target = self.root / "legacy-default-off-target"
        env = dict(os.environ)
        env.pop("RUNNER_ENABLE_HERMES_EXCLUSION", None)
        result = subprocess.run(
            ["bash", str(RESTORE), str(source), str(target), "47", "legacy-artifact-47",
             str(self.root / "legacy-default-summary"), str(self.root / "legacy-default-verified")],
            env=env, text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        restored = target / "remote-hermes-data"
        self.assertTrue((restored / "config.yaml").is_file())
        self.assertTrue((restored / "memories/README.md").is_file())
        self.assertEqual((restored / "hermes-agent/old.py").read_bytes(), b"legacy-checkout")

    def test_legacy_snapshot_and_carried_forward_archive_skip_hermes_agent(self):
        source = legacy_snapshot(self.root / "legacy-source", "45")
        summary = self.root / "legacy-summary.txt"
        verified = self.root / "legacy-verified.txt"
        summary.write_text("run_id=45\nrestored=1\nskipped=0\n", encoding="utf-8")
        verified.write_text("hermes-data\n", encoding="utf-8")

        current = self.root / "carried-current"
        current.mkdir()
        success_file = current / "successful.txt"
        failed_file = current / "failed.txt"
        metadata_file = current / "carried-forward.json"
        success_file.write_text("", encoding="utf-8")
        failed_file.write_text("hermes-data (time budget)\n", encoding="utf-8")

        carry = subprocess.run(
            ["python3", str(CARRY), "--snapshot-dir", str(current),
             "--successful-file", str(success_file), "--failed-file", str(failed_file),
             "--carried-forward-file", str(metadata_file), "--restore-script", str(RESTORE),
             "--artifact-dir", str(source), "--artifact-summary", str(summary),
             "--artifact-verified", str(verified), "--max-generation", "3"],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(carry.returncode, 0, carry.stdout + carry.stderr)
        self.assertEqual(success_file.read_text().splitlines(), ["hermes-data"])
        self.assertTrue((current / "hermes-data.tar.gz").exists())

        # Build a new-format manifest for the carried archive just as the runner
        # does after carry-forward, retaining the manifest schema unchanged.
        subprocess.run(
            ["python3", str(BUILD_MANIFEST), "--dir", str(current),
             "--runner-id", "runner", "--run-id", "46", "--run-number", "46",
             "--run-attempt", "1", "--artifact-name", "artifact-46", "--sha", "deadbeef",
             "--ref", "refs/heads/Singh", "--ok", "hermes-data",
             "--failed", *failed_file.read_text().splitlines(),
             "--carried-forward-file", str(metadata_file)],
            check=True, text=True, capture_output=True,
        )
        target = self.root / "carried-target"
        result = subprocess.run(
            ["bash", str(RESTORE), str(current), str(target), "46", "artifact-46",
             str(self.root / "carried-summary"), str(self.root / "carried-verified")],
            env={**os.environ, "RUNNER_ENABLE_HERMES_EXCLUSION": "true"},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        restored = target / "remote-hermes-data"
        self.assertTrue((restored / "config.yaml").exists())
        self.assertTrue((restored / "memories/README.md").exists())
        self.assertFalse((restored / "hermes-agent").exists())

    def test_workspace_does_not_inherit_hermes_component_exclusion(self):
        source = self.root / "workspace"
        (source / "hermes-agent").mkdir(parents=True)
        (source / "nested" / "hermes-agent").mkdir(parents=True)
        (source / "hermes-agent" / "keep.py").write_text("workspace-root", encoding="utf-8")
        (source / "nested" / "hermes-agent" / "keep.py").write_text("workspace-nested", encoding="utf-8")
        args = subprocess.run(
            ["python3", str(AUDIT), "--exclusions", str(EXCLUSIONS),
             "--component", "workspace", "--print-rsync-args"],
            text=True, capture_output=True, check=True,
        ).stdout.splitlines()
        staged = self.root / "workspace-staged"
        staged.mkdir()
        subprocess.run(["rsync", "-a", *args, str(source) + "/", str(staged) + "/"], check=True)
        self.assertTrue((staged / "hermes-agent/keep.py").exists())
        self.assertTrue((staged / "nested/hermes-agent/keep.py").exists())

    def test_replacement_failure_rolls_back_state_and_prepared_checkout(self):
        source = snapshot(self.root / "rollback-snapshot", "44")
        target = self.root / "rollback-target"
        hermes = target / "remote-hermes-data"
        (hermes / "hermes-agent").mkdir(parents=True)
        (hermes / "hermes-agent" / "prepared.py").write_text("prepared", encoding="utf-8")
        (hermes / "old-state.txt").write_text("old-state", encoding="utf-8")

        wrapper = self.root / "bin"
        wrapper.mkdir()
        python = wrapper / "python3"
        python.write_text(
            "#!/usr/bin/python3\\n"
            "import os, runpy, sys\\n"
            "from pathlib import Path\\n"
            "if len(sys.argv) > 1 and sys.argv[1].endswith('/replace_directory_contents.py'):\\n"
            "    original = os.replace\\n"
            "    def fail_promotion_once(source, destination):\\n"
            "        source_path = Path(source)\\n"
            "        destination_path = Path(destination)\\n"
            "        if (source_path.parent.name == 'payload' and\\n"
            "                destination_path.parent.name == 'remote-hermes-data' and\\n"
            "                source_path.name == 'sessions'):\\n"
            "            raise OSError('synthetic in-place promotion failure')\\n"
            "        return original(source, destination)\\n"
            "    os.replace = fail_promotion_once\\n"
            "    runpy.run_path(sys.argv[1], run_name='__main__')\\n"
            "else:\\n"
            "    os.execv('/usr/bin/python3', ['python3', *sys.argv[1:]])\\n",
            encoding="utf-8",
        )
        python.chmod(0o755)
        result = subprocess.run(
            ["bash", str(RESTORE), str(source), str(target), "44", "artifact-44",
             str(self.root / "rollback-summary"), str(self.root / "rollback-verified")],
            env={**os.environ, "PATH": str(wrapper) + ":/usr/bin:/bin",
                 "RUNNER_ENABLE_HERMES_EXCLUSION": "true"},
            text=True, capture_output=True, check=False,
        )
        # All existing state must be rolled back; restore correctly reports
        # failure because this component was not promoted.
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((hermes / "old-state.txt").read_text(), "old-state")
        self.assertEqual((hermes / "hermes-agent/prepared.py").read_text(), "prepared")
        self.assertFalse((hermes / "config.yaml").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
