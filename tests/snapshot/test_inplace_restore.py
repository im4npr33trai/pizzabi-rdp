#!/usr/bin/env python3
"""Synthetic tests for in-place restore, rollback, and bind-mount visibility."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
RESTORE = ROOT / ".github/scripts/restore-snapshot.sh"
REPLACE = ROOT / ".github/scripts/replace_directory_contents.py"
MOUNT_CHECK = ROOT / ".github/scripts/check-mount-visibility.sh"
MANIFEST = ROOT / ".github/scripts/build_manifest.py"
WORKFLOW = ROOT / ".github/workflows/arch-remote.yml"

spec = importlib.util.spec_from_file_location("replace_directory_contents", REPLACE)
replace_module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(replace_module)


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def write_snapshot(root: Path, run_id: str, payload: bytes) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "workspace.tar.gz"
    import io
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo("restored.txt")
        info.size = len(payload)
        handle.addfile(info, io.BytesIO(payload))
    manifest = {
        "artifact_name": f"artifact-{run_id}",
        "runner_id": "synthetic-bind-mount",
        "run_id": str(run_id),
        "run_number": str(run_id),
        "run_attempt": "1",
        "sha": "synthetic",
        "ref": "refs/heads/synthetic",
        "created_at": "2026-12-07T00:00:00Z",
        "successful_archives": ["workspace"],
        "failed_archives": [],
        "carried_forward": {},
    }
    manifest_path = root / "snapshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (root / "checksums.sha256").write_text(
        f"{digest(manifest_path)}  snapshot-manifest.json\n"
        f"{digest(archive)}  workspace.tar.gz\n",
        encoding="utf-8",
    )
    return root


class InPlaceRestoreUnitTests(unittest.TestCase):
    def test_success_preserves_target_inode_and_hermes_checkout(self):
        with tempfile.TemporaryDirectory(prefix="in-place-restore-") as temp:
            root = Path(temp)
            target = root / "remote-hermes-data"
            target.mkdir()
            (target / "old-state.txt").write_text("old")
            (target / "hermes-agent").mkdir()
            checkout_file = target / "hermes-agent" / "prepared.py"
            checkout_file.write_text("prepared checkout")
            checkout_inode = (target / "hermes-agent").stat().st_ino
            target_inode = target.stat().st_ino

            payload = root / "payload"
            payload.mkdir()
            (payload / "config.yaml").write_text("new config")

            replace_module.replace_contents(target, payload, root, ("hermes-agent",))

            self.assertEqual(target.stat().st_ino, target_inode)
            self.assertEqual((target / "config.yaml").read_text(), "new config")
            self.assertEqual((target / "hermes-agent" / "prepared.py").read_text(),
                             "prepared checkout")
            self.assertEqual((target / "hermes-agent").stat().st_ino, checkout_inode)
            self.assertFalse((target / "old-state.txt").exists())

    def test_mid_promotion_failure_restores_previous_contents_and_inode(self):
        with tempfile.TemporaryDirectory(prefix="in-place-rollback-") as temp:
            root = Path(temp)
            target = root / "remote-workspace"
            target.mkdir()
            (target / "old-a.txt").write_text("old-a")
            (target / "old-b.txt").write_text("old-b")
            inode = target.stat().st_ino
            payload = root / "payload"
            payload.mkdir()
            (payload / "new-a.txt").write_text("new-a")
            (payload / "new-b.txt").write_text("new-b")

            real_replace = os.replace
            injected = {"done": False}
            def fail_once(source, destination):
                source_path = Path(source)
                destination_path = Path(destination)
                if (not injected["done"] and source_path.parent == payload and
                        destination_path.parent == target and source_path.name == "new-b.txt"):
                    injected["done"] = True
                    raise OSError("synthetic mid-promotion failure")
                return real_replace(source, destination)

            with mock.patch.object(replace_module.os, "replace", side_effect=fail_once):
                with self.assertRaises(replace_module.PromotionError) as raised:
                    replace_module.replace_contents(target, payload, root)
            self.assertFalse(raised.exception.rollback_failed)
            self.assertEqual(target.stat().st_ino, inode)
            self.assertEqual((target / "old-a.txt").read_text(), "old-a")
            self.assertEqual((target / "old-b.txt").read_text(), "old-b")
            self.assertFalse((target / "new-a.txt").exists())
            self.assertFalse((target / "new-b.txt").exists())
            self.assertFalse(list(root.glob(".restore-rollback-*")))

    def test_rollback_directory_must_be_outside_target(self):
        with tempfile.TemporaryDirectory(prefix="in-place-path-check-") as temp:
            root = Path(temp)
            target = root / "mounted"
            target.mkdir()
            payload = root / "payload"
            payload.mkdir()
            with self.assertRaises(replace_module.PromotionError):
                replace_module.replace_contents(target, payload, target)


class MountVisibilityTests(unittest.TestCase):
    def test_mismatch_fails_and_host_token_is_cleaned(self):
        with tempfile.TemporaryDirectory(prefix="mount-token-mismatch-") as temp:
            root = Path(temp)
            host_dir = root / "host"
            host_dir.mkdir()
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_docker = fake_bin / "docker"
            fake_docker.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$*\" == *\" cat \"* ]]; then printf 'wrong-token'; exit 0; fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_docker.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            result = subprocess.run(
                ["bash", str(MOUNT_CHECK), "synthetic", f"{host_dir}=/persist"],
                env=env, text=True, capture_output=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Mount visibility mismatch", result.stdout + result.stderr)
            self.assertEqual(list(host_dir.iterdir()), [])

    def test_incomplete_rollback_is_fatal_for_drive_and_artifact_restore(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        drive_start = content.index("      - name: Restore Google Drive Snapshot")
        drive_end = content.index("\\n      - name:", drive_start + 10)
        drive = content[drive_start:drive_end]
        artifact_start = content.index("      - name: Restore Previous Workspace")
        artifact_end = content.index("      - name: Verify Restored Bind Mount Visibility", artifact_start)
        artifact = content[artifact_start:artifact_end]
        self.assertIn('DRIVE_RESTORE_STATUS" -eq 2', drive)
        self.assertIn("exit 2", drive)
        self.assertIn('RESTORE_STATUS" -eq 2', artifact)
        self.assertIn("exit 2", artifact)

    def test_all_post_restore_services_and_migrations_require_mount_visibility(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        for name in (
            "Migrate Legacy Project and OMX Session Data",
            "Restore Ownership and Start Session Services",
            "Run Additional Terminal Utilities",
            "Start Agent Proxy Services",
            "Verify Agent Proxy Services",
            "Verify Development Environment and SSH",
            "Maintain Remote Linux Session",
        ):
            start = content.index("      - name: " + name)
            end = content.index("\n      - name:", start + 10)
            block = content[start:end]
            self.assertIn("steps.mount_check_after_restore.outcome == 'success'", block, name)

    def test_workflow_blocks_snapshot_and_upload_when_either_mount_check_fails(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("id: mount_check_after_restore", content)
        self.assertIn("id: mount_check_before_snapshot", content)
        snapshot_step = content.split("      - name: Create Workspace Snapshot", 1)[1]
        upload_step = content.split("      - name: Upload Workspace Artifact", 1)[1]
        self.assertIn("steps.mount_check_after_restore.outcome == 'success'", snapshot_step)
        self.assertIn("steps.mount_check_before_snapshot.outcome == 'success'", snapshot_step)
        self.assertIn("steps.snapshot.outputs.created == 'true'", upload_step)


@unittest.skipUnless(shutil.which("docker"), "Docker is not available")
class BindMountContainerIntegrationTests(unittest.TestCase):
    def test_live_bind_mount_restore_write_and_snapshot_restore_round_trip(self):
        with tempfile.TemporaryDirectory(prefix="docker-bind-restore-") as temp:
            root = Path(temp)
            first_snapshot = write_snapshot(root / "first-snapshot", "801", b"restored-v1")
            first_target = root / "first-target"
            mounted_workspace = first_target / "remote-workspace"
            mounted_workspace.mkdir(parents=True)
            container = f"mount-restore-test-{os.getpid()}"
            second_container = f"mount-restore-next-{os.getpid()}"
            names = [container, second_container]
            try:
                subprocess.run(
                    ["docker", "run", "-d", "--name", container,
                     "-v", f"{mounted_workspace}:/workspace",
                     "ubuntu:24.04", "sleep", "infinity"],
                    check=True, text=True, capture_output=True,
                )
                inode = mounted_workspace.stat().st_ino
                result = subprocess.run(
                    ["bash", str(RESTORE), str(first_snapshot), str(first_target),
                     "801", "artifact-801", str(root / "summary-1"),
                     str(root / "verified-1")],
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(mounted_workspace.stat().st_ino, inode)
                visible = subprocess.run(
                    ["docker", "exec", container, "cat", "/workspace/restored.txt"],
                    text=True, capture_output=True, check=True,
                )
                self.assertEqual(visible.stdout, "restored-v1")

                subprocess.run(
                    ["docker", "exec", container, "sh", "-c",
                     "printf '%s' container-write > /workspace/from-container.txt"],
                    check=True, text=True, capture_output=True,
                )
                self.assertEqual((mounted_workspace / "from-container.txt").read_text(),
                                 "container-write")
                subprocess.run(
                    ["bash", str(MOUNT_CHECK), container, f"{mounted_workspace}=/workspace"],
                    check=True, text=True, capture_output=True,
                )

                second_snapshot = root / "second-snapshot"
                second_snapshot.mkdir()
                archive = second_snapshot / "workspace.tar.gz"
                with tarfile.open(archive, "w:gz") as handle:
                    for child in sorted(mounted_workspace.iterdir()):
                        handle.add(child, arcname=child.name, recursive=True)
                built = subprocess.run(
                    ["python3", str(MANIFEST),
                     "--dir", str(second_snapshot),
                     "--runner-id", "synthetic-bind-mount",
                     "--run-id", "802",
                     "--run-number", "802",
                     "--run-attempt", "1",
                     "--artifact-name", "artifact-802",
                     "--sha", "synthetic",
                     "--ref", "refs/heads/synthetic",
                     "--ok", "workspace"],
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(built.returncode, 0, built.stdout + built.stderr)

                successor_target = root / "successor-target"
                successor_workspace = successor_target / "remote-workspace"
                successor_workspace.mkdir(parents=True)
                subprocess.run(
                    ["docker", "run", "-d", "--name", second_container,
                     "-v", f"{successor_workspace}:/workspace",
                     "ubuntu:24.04", "sleep", "infinity"],
                    check=True, text=True, capture_output=True,
                )
                restored = subprocess.run(
                    ["bash", str(RESTORE), str(second_snapshot), str(successor_target),
                     "802", "artifact-802", str(root / "summary-2"),
                     str(root / "verified-2")],
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
                data = subprocess.run(
                    ["docker", "exec", second_container, "cat", "/workspace/from-container.txt"],
                    text=True, capture_output=True, check=True,
                )
                self.assertEqual(data.stdout, "container-write")
            finally:
                for name in names:
                    subprocess.run(["docker", "rm", "-f", name],
                                   text=True, capture_output=True, check=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
