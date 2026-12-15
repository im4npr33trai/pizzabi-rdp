#!/usr/bin/env python3
"""Synthetic tests for Herdr startup and generated-worktree/build exclusions.

All filesystem fixtures live under TemporaryDirectory. These tests never touch
runner mounts, real workspaces, OpenCode state, or agent sessions.
"""
from __future__ import annotations

import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/arch-remote.yml"
AUDIT = ROOT / ".github/scripts/audit_archive.py"
BUILD_EXCLUSIONS = ROOT / ".github/scripts/snapshot-exclusions.txt"
OPENCODE_EXCLUSIONS = ROOT / ".github/scripts/opencode-data-exclusions.txt"


def extract_step_run(step_name: str) -> str:
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    step_start = next(
        (i for i, line in enumerate(lines) if line.strip() == "- name: " + step_name),
        None,
    )
    if step_start is None:
        raise AssertionError(f"workflow step not found: {step_name}")
    run_start = next(
        (i for i in range(step_start, len(lines)) if lines[i].strip() == "run: |"),
        None,
    )
    if run_start is None:
        raise AssertionError(f"workflow step has no run block: {step_name}")
    indent = len(lines[run_start]) - len(lines[run_start].lstrip())
    body = []
    for line in lines[run_start + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line[indent + 2:] if line.strip() else "")
    return "\n".join(body) + "\n"


def audit_args(component: str, exclusions: Path, kind: str) -> list[str]:
    result = subprocess.run(
        [
            "python3", str(AUDIT), "--exclusions", str(exclusions),
            "--component", component, f"--print-{kind}-args",
        ],
        text=True, capture_output=True, check=True,
    )
    return result.stdout.splitlines()


def stage_and_archive(source: Path, staged: Path, archive: Path,
                      exclusions: Path, component: str) -> None:
    staged.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["rsync", "-a", *audit_args(component, exclusions, "rsync"),
         str(source) + "/", str(staged) + "/"],
        text=True, capture_output=True, check=True,
    )
    subprocess.run(
        ["tar", *audit_args(component, exclusions, "tar"),
         "-czf", str(archive), "-C", str(staged), "."],
        text=True, capture_output=True, check=True,
    )
    audited = subprocess.run(
        ["python3", str(AUDIT), "--source", str(staged), "--archive", str(archive),
         "--exclusions", str(exclusions), "--component", component],
        text=True, capture_output=True, check=False,
    )
    if audited.returncode:
        raise AssertionError(audited.stdout + audited.stderr)


def archive_names(path: Path) -> set[str]:
    with tarfile.open(path, "r:gz") as handle:
        return set(handle.getnames())


class GeneratedOutputExclusionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="runner-exclusion-fixture-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_opencode_worktrees_are_kept_except_nested_target_directories(self):
        source = self.root / "opencode-data"
        (source / "worktree" / "repo-a" / ".git").mkdir(parents=True)
        (source / "worktree" / "repo-a" / "src").mkdir()
        (source / "worktree" / "repo-a" / "target" / "debug").mkdir(parents=True)
        (source / "worktree" / "ea3529" / "m5-d01" / "target" / "debug").mkdir(parents=True)
        (source / "worktree" / "target" / "debug").mkdir(parents=True)
        (source / "other" / "target" / "debug").mkdir(parents=True)
        (source / "worktree" / "repo-a" / "src" / "main.rs").write_text(
            "synthetic worktree source", encoding="utf-8"
        )
        (source / "worktree" / "repo-a" / "target" / "debug" / "app").write_text(
            "generated build output", encoding="utf-8"
        )
        (source / "worktree" / "ea3529" / "m5-d01" / "target" / "debug" / "app").write_text(
            "nested generated build output", encoding="utf-8"
        )
        (source / "worktree" / "target" / "debug" / "app").write_text(
            "root-level generated build output", encoding="utf-8"
        )
        (source / "other" / "target" / "debug" / "kept").write_text(
            "target outside OpenCode worktree must remain", encoding="utf-8"
        )
        (source / "auth.json").write_text('{"token":"placeholder"}', encoding="utf-8")
        (source / "storage").mkdir()
        (source / "storage" / "session.db").write_text(
            "synthetic session state", encoding="utf-8"
        )

        staged = self.root / "staged-opencode"
        archive = self.root / "opencode-data.tar.gz"
        stage_and_archive(source, staged, archive, OPENCODE_EXCLUSIONS, "opencode-data")

        # Worktree source and Git metadata remain; only target/ trees are omitted.
        self.assertTrue((staged / "worktree" / "repo-a" / "src" / "main.rs").is_file())
        self.assertTrue((staged / "worktree" / "repo-a" / ".git").is_dir())
        self.assertFalse((staged / "worktree" / "repo-a" / "target").exists())
        self.assertFalse((staged / "worktree" / "ea3529" / "m5-d01" / "target").exists())
        self.assertFalse((staged / "worktree" / "target").exists())
        self.assertTrue((staged / "other" / "target" / "debug" / "kept").is_file())

        # Exclusion never deletes or mutates the live source directories.
        self.assertTrue((source / "worktree" / "repo-a" / "target" / "debug" / "app").is_file())
        names = archive_names(archive)
        self.assertIn("./worktree/repo-a/src/main.rs", names)
        self.assertIn("./worktree/repo-a/.git", names)
        self.assertIn("./other/target/debug/kept", names)
        self.assertFalse(any(name.startswith("./worktree/") and "/target/" in name
                             for name in names), names)
        self.assertIn("./auth.json", names)
        self.assertIn("./storage/session.db", names)

    def test_cargo_target_directories_are_excluded_without_mutating_source(self):
        source = self.root / "workspace"
        (source / "project" / "src").mkdir(parents=True)
        (source / "project" / "target" / "debug").mkdir(parents=True)
        (source / "nested" / "crate" / "target" / "debug").mkdir(parents=True)
        (source / "project" / "Cargo.toml").write_text(
            "[package]\nname='fixture'\nversion='0.1.0'\n", encoding="utf-8"
        )
        (source / "project" / "src" / "main.rs").write_text(
            "fn main() {}", encoding="utf-8"
        )
        (source / "project" / "target" / "debug" / "app").write_text(
            "synthetic binary", encoding="utf-8"
        )
        (source / "nested" / "crate" / "target" / "debug" / "build-output").write_text(
            "synthetic build output", encoding="utf-8"
        )

        staged = self.root / "staged-workspace"
        archive = self.root / "workspace.tar.gz"
        stage_and_archive(source, staged, archive, BUILD_EXCLUSIONS, "workspace")

        # Exclusion is an archive policy, not destructive workspace cleanup.
        self.assertTrue((source / "project" / "target" / "debug" / "app").is_file())
        self.assertTrue(
            (source / "nested" / "crate" / "target" / "debug" / "build-output").is_file()
        )
        self.assertFalse((staged / "project" / "target").exists())
        self.assertFalse((staged / "nested" / "crate" / "target").exists())
        names = archive_names(archive)
        self.assertIn("./project/Cargo.toml", names)
        self.assertIn("./project/src/main.rs", names)
        self.assertFalse(any("/target/" in name for name in names), names)

    def test_cleanup_step_does_not_delete_cargo_target_directories(self):
        lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
        starts = [
            index for index, line in enumerate(lines)
            if line.strip() == "cleanup_project_outputs() {"
        ]
        self.assertEqual(len(starts), 2, "both container and fallback cleanup paths expected")
        for start in starts:
            closing = next(
                (index for index in range(start + 1, len(lines)) if lines[index].strip() == "}"),
                None,
            )
            self.assertIsNotNone(closing, "cleanup function closing brace not found")
            function_body = "\\n".join(lines[start + 1:closing])
            self.assertNotIn("-name target", function_body)

    def test_herdr_server_starts_after_restore_and_proxy_setup(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        ordered_steps = [
            "      - name: Restore Ownership and Start Session Services",
            "      - name: Start Agent Proxy Services",
            "      - name: Verify Agent Proxy Services",
            "      - name: Start Herdr Server",
            "      - name: Verify Development Environment and SSH",
            "      - name: Maintain Remote Linux Session",
        ]
        positions = [workflow.index(step) for step in ordered_steps]
        self.assertEqual(positions, sorted(positions))

        startup = extract_step_run("Start Herdr Server")
        self.assertIn('nohup "$HERDR_BIN" server', startup)
        self.assertIn("herdr status server", startup)
        self.assertIn("tail -80", startup)
        shutdown = extract_step_run("Flush Herdr Sessions Before Snapshot")
        self.assertIn("herdr server stop", shutdown)


if __name__ == "__main__":
    unittest.main(verbosity=2)
