#!/usr/bin/env python3
"""Transactional in-place replacement for directories used as container bind mounts."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path


class PromotionError(RuntimeError):
    def __init__(self, message: str, *, rollback_failed: bool = False):
        super().__init__(message)
        self.rollback_failed = rollback_failed


def _remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path)


def replace_contents(
    target: Path,
    payload: Path,
    rollback_parent: Path,
    preserve_top_level: tuple[str, ...] = (),
) -> Path:
    if target.is_symlink() or payload.is_symlink():
        raise PromotionError("target and payload roots must not be symlinks")
    if not payload.is_dir():
        raise PromotionError("payload directory is missing")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or not target.is_dir():
        raise PromotionError("target must be a real directory")

    target = target.resolve(strict=True)
    payload = payload.resolve(strict=True)
    rollback_parent.mkdir(parents=True, exist_ok=True)
    rollback_parent = rollback_parent.resolve(strict=True)
    if target.parent != rollback_parent:
        raise PromotionError("rollback directory must be a sibling of the mounted target")
    if payload == target or target in payload.parents or payload in target.parents:
        raise PromotionError("payload and target must be separate directory trees")

    preserve = set(preserve_top_level)
    if any(not name or name in (".", "..") or "/" in name for name in preserve):
        raise PromotionError("preserved names must be single path segments")

    backup = Path(tempfile.mkdtemp(
        prefix=f".restore-rollback-{target.name}-",
        dir=rollback_parent,
    ))
    backed_up: list[str] = []
    installed: list[str] = []

    try:
        # Keep the target directory itself in place. Only its children are moved.
        for entry in sorted(target.iterdir(), key=lambda item: item.name):
            if entry.name in preserve:
                continue
            os.replace(entry, backup / entry.name)
            backed_up.append(entry.name)

        for entry in sorted(payload.iterdir(), key=lambda item: item.name):
            if entry.name in preserve:
                # A preserved prepared entry must never be replaced by an archive.
                continue
            destination = target / entry.name
            if destination.exists() or destination.is_symlink():
                raise OSError(f"unexpected destination collision: {entry.name}")
            os.replace(entry, destination)
            installed.append(entry.name)

    except Exception as promotion_error:
        rollback_errors: list[str] = []
        for name in reversed(installed):
            try:
                _remove(target / name)
            except OSError as error:
                rollback_errors.append(f"remove {name}: {type(error).__name__}")

        for name in reversed(backed_up):
            source = backup / name
            destination = target / name
            try:
                if destination.exists() or destination.is_symlink():
                    _remove(destination)
                os.replace(source, destination)
            except OSError as error:
                rollback_errors.append(f"restore {name}: {type(error).__name__}")

        if rollback_errors:
            raise PromotionError(
                f"promotion failed ({type(promotion_error).__name__}); rollback incomplete; "
                f"backup retained at {backup}; " + "; ".join(rollback_errors),
                rollback_failed=True,
            ) from promotion_error

        try:
            shutil.rmtree(backup)
        except OSError:
            pass
        raise PromotionError(
            f"promotion failed ({type(promotion_error).__name__}); previous contents restored"
        ) from promotion_error

    try:
        shutil.rmtree(backup)
    except OSError as error:
        print(
            f"::warning::Restore succeeded but old-content rollback directory remains at "
            f"{backup} ({type(error).__name__}).",
            file=sys.stderr,
        )
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--rollback-parent", required=True, type=Path)
    parser.add_argument("--preserve-top-level", default="")
    args = parser.parse_args()
    preserve = tuple(name for name in args.preserve_top_level.split(",") if name)
    try:
        target = replace_contents(args.target, args.payload, args.rollback_parent, preserve)
    except PromotionError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 2 if error.rollback_failed else 1
    except OSError as error:
        print(f"::error::In-place restore failed ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(f"Promoted restored contents in place: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
