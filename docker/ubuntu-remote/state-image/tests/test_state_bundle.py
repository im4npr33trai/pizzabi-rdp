"""Regression tests for runner snapshot archive path and link validation."""

from __future__ import annotations

import hashlib
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from state_bundle import sanitize_codex_runtime_socket, validate_archives


class ValidateArchivesTests(unittest.TestCase):
    def make_archive(self, directory: Path, members: list[tarfile.TarInfo]) -> Path:
        archive = directory / "claude-data.tar.gz"
        with tarfile.open(archive, "w:gz") as handle:
            for member in members:
                handle.addfile(member)
        return archive

    @staticmethod
    def symlink(name: str, target: str) -> tarfile.TarInfo:
        member = tarfile.TarInfo(name)
        member.type = tarfile.SYMTYPE
        member.linkname = target
        return member

    @staticmethod
    def hardlink(name: str, target: str) -> tarfile.TarInfo:
        member = tarfile.TarInfo(name)
        member.type = tarfile.LNKTYPE
        member.linkname = target
        return member

    def test_allows_nested_relative_symlink_that_resolves_inside_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            # This is the layout reported by the failed publisher run. The
            # target walks back to the archive root, then into agents/.
            self.make_archive(directory, [
                self.symlink(
                    "./plugins/marketplaces/ruflo/plugin/agents",
                    "../../../../agents",
                )
            ])
            validate_archives(directory)

    def test_allows_relative_symlink_with_parent_components_when_contained(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_archive(directory, [
                self.symlink("plugins/marketplaces/tool/current", "../../shared/current")
            ])
            validate_archives(directory)

    def test_rejects_symlink_that_escapes_archive_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_archive(directory, [
                self.symlink(
                    "plugins/marketplaces/ruflo/plugin/agents",
                    "../../../../../outside",
                )
            ])
            with self.assertRaisesRegex(ValueError, "Unsafe link"):
                validate_archives(directory)

    def test_rejects_absolute_symlink_target(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_archive(directory, [self.symlink("plugins/agents", "/etc/passwd")])
            with self.assertRaisesRegex(ValueError, "Unsafe link"):
                validate_archives(directory)

    def test_hardlink_target_is_resolved_from_archive_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_archive(directory, [self.hardlink("links/agents", "plugins/agents")])
            validate_archives(directory)

    def test_rejects_hardlink_target_that_escapes_archive_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_archive(directory, [self.hardlink("links/agents", "../../outside")])
            with self.assertRaisesRegex(ValueError, "Unsafe link"):
                validate_archives(directory)

    def test_rejects_member_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            member = tarfile.TarInfo("../outside")
            member.size = 0
            self.make_archive(directory, [member])
            with self.assertRaisesRegex(ValueError, "Unsafe path"):
                validate_archives(directory)


    def test_sanitizes_only_known_ephemeral_codex_daemon_socket(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            archive = directory / "codex-data.tar.gz"
            with tarfile.open(archive, "w:gz") as handle:
                handle.addfile(self.symlink(
                    "./app-server-daemon/daemon-updater.sock",
                    "/tmp/codex-daemon-1001/" + "a" * 64,
                ))
                handle.addfile(self.symlink(
                    "./app-server-control/app-server-control.sock",
                    "/tmp/codex-daemon-1001/" + "b" * 64,
                ))
                regular = tarfile.TarInfo("keep-me.txt")
                regular.size = 4
                import io
                handle.addfile(regular, io.BytesIO(b"keep"))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (directory / "checksums.sha256").write_text(
                f"{digest}  codex-data.tar.gz\n", encoding="utf-8"
            )

            sanitize_codex_runtime_socket(directory)

            with tarfile.open(archive, "r:gz") as handle:
                names = handle.getnames()
            self.assertEqual(names, ["keep-me.txt"])
            updated_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertIn(updated_digest, (directory / "checksums.sha256").read_text())
            validate_archives(directory)

    def test_rewrites_absolute_symlink_that_points_inside_codex_home(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            archive = directory / "codex-data.tar.gz"
            with tarfile.open(archive, "w:gz") as handle:
                handle.addfile(self.symlink(
                    "./packages/app-server-daemon/current",
                    "/home/remote/.codex/packages/app-server-daemon/releases/0.173.0-x86_64-unknown-linux-musl",
                ))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (directory / "checksums.sha256").write_text(
                f"{digest}  codex-data.tar.gz\n", encoding="utf-8"
            )

            sanitize_codex_runtime_socket(directory)

            with tarfile.open(archive, "r:gz") as handle:
                member = handle.getmember("./packages/app-server-daemon/current")
            self.assertEqual(
                member.linkname,
                "releases/0.173.0-x86_64-unknown-linux-musl",
            )
            updated_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksum_lines = (directory / "checksums.sha256").read_text().splitlines()
            self.assertIn(f"{updated_digest}  codex-data.tar.gz", checksum_lines)
            validate_archives(directory)

    def test_rejects_absolute_codex_symlink_outside_codex_home(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            archive = directory / "codex-data.tar.gz"
            with tarfile.open(archive, "w:gz") as handle:
                handle.addfile(self.symlink("packages/escape", "/etc/passwd"))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (directory / "checksums.sha256").write_text(
                f"{digest}  codex-data.tar.gz\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "outside CODEX_HOME"):
                sanitize_codex_runtime_socket(directory)

    def test_rejects_external_symlink_without_mutating_original_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            archive = directory / "codex-data.tar.gz"
            with tarfile.open(archive, "w:gz") as handle:
                handle.addfile(self.symlink("app-server-daemon/other-link", "/etc/passwd"))
            original_bytes = archive.read_bytes()
            digest = hashlib.sha256(original_bytes).hexdigest()
            (directory / "checksums.sha256").write_text(
                f"{digest}  codex-data.tar.gz\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "outside CODEX_HOME"):
                sanitize_codex_runtime_socket(directory)
            self.assertEqual(archive.read_bytes(), original_bytes)


if __name__ == "__main__":
    unittest.main()
