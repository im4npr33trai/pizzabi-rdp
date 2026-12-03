"""Regression tests for runner snapshot archive path and link validation."""

from __future__ import annotations

import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from state_bundle import validate_archives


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


if __name__ == "__main__":
    unittest.main()
