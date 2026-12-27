#!/usr/bin/env python3
"""Shared fail-closed helpers for the LiteLLM image patchers.

This module is a library, not a patcher: it owns no patch target. Each
``patch_<topic>.py`` script declares its own specs and checks, and calls
these helpers for the digest checks, anchor replacement, atomic write and
``apply``/``verify`` command line they all share.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypeVar


class TargetSpec(Protocol):
    """What every patcher's spec exposes to the shared helpers."""

    @property
    def path(self) -> str:
        """Installed file the spec patches."""
        ...

    @property
    def patched_sha256(self) -> str:
        """Reviewed digest of the patched file."""
        ...


SpecT = TypeVar("SpecT", bound=TargetSpec)


@dataclass(frozen=True)
class AnchorPatchSpec:
    """One installed file patched by exact, single-occurrence anchors."""

    path: str
    original_sha256: str
    patched_sha256: str
    replacements: tuple[tuple[str, str], ...]


def sha256_text(text: str) -> str:
    """Return the hex SHA-256 digest of ``text`` encoded as UTF-8."""
    return hashlib.sha256(text.encode()).hexdigest()


def require_original(text: str, path: str, original_sha256: str) -> None:
    """Refuse any upstream bytes other than the reviewed source."""
    if sha256_text(text) != original_sha256:
        raise RuntimeError(f"unreviewed upstream bytes at {path}")


def require_digest(text: str, path: str, patched_sha256: str) -> None:
    """Refuse a patched result whose digest differs from the reviewed one."""
    digest = sha256_text(text)
    if digest != patched_sha256:
        raise RuntimeError(f"patched digest mismatch at {path}: got {digest}")


def verify_result(
    text: str,
    spec: TargetSpec,
    check: Callable[[str], None],
    *,
    allow_pending_hash: bool = False,
) -> None:
    """Pin the digest, run the patcher's own ``check``, then compile."""
    if not allow_pending_hash:
        require_digest(text, spec.path, spec.patched_sha256)
    check(text)
    compile(text, spec.path, "exec")


def replace_anchors(
    text: str, path: str, replacements: Sequence[tuple[str, str]]
) -> str:
    """Replace each anchor that occurs exactly once; refuse anything else."""
    patched = text
    for old, new in replacements:
        count = patched.count(old)
        if count != 1:
            raise RuntimeError(
                f"expected one patch anchor at {path}, found {count}"
            )
        patched = patched.replace(old, new, 1)
    return patched


def anchor_patch_text(text: str, spec: AnchorPatchSpec) -> str:
    """Check the upstream pin, then apply the spec's anchor replacements."""
    require_original(text, spec.path, spec.original_sha256)
    return replace_anchors(text, spec.path, spec.replacements)


def write_atomically(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one rename, keeping its mode."""
    mode = path.stat().st_mode
    temporary = path.with_suffix(path.suffix + ".cordana-tmp")
    temporary.write_text(text)
    os.chmod(temporary, mode)
    temporary.replace(path)


def apply_file(
    path: str, patch: Callable[[str], str], verify: Callable[[str], None]
) -> None:
    """Patch ``path`` in place; write only a result that passed ``verify``."""
    target = Path(path)
    patched = patch(target.read_text())
    verify(patched)
    write_atomically(target, patched)


def verify_file(path: str, verify: Callable[[str], None]) -> None:
    """Check the bytes installed at ``path`` without changing them."""
    verify(Path(path).read_text())


def run(
    specs: Sequence[SpecT],
    apply_spec: Callable[[SpecT], None],
    verify_spec: Callable[[SpecT], None],
) -> int:
    """Run the shared ``apply``/``verify`` command line over ``specs``."""
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("apply", "verify"))
    args = parser.parse_args()
    action = apply_spec if args.command == "apply" else verify_spec
    for spec in specs:
        action(spec)
    return 0


def run_patcher(
    specs: Sequence[SpecT],
    patch_text: Callable[[str, SpecT], str],
    verify_text: Callable[[str, SpecT], None],
    *,
    verify_patched: Callable[[str, SpecT], None] | None = None,
) -> int:
    """Wire one patcher's ``patch_text``/``verify_text`` to the command line.

    ``verify_patched`` checks a fresh result before it is written; it
    defaults to ``verify_text``, which checks installed bytes.
    """
    check_fresh = verify_text if verify_patched is None else verify_patched

    def apply_spec(spec: SpecT) -> None:
        """Patch one spec's file in place after the fresh-result check."""
        apply_file(
            spec.path,
            lambda source: patch_text(source, spec),
            lambda patched: check_fresh(patched, spec),
        )

    def verify_spec(spec: SpecT) -> None:
        """Check one spec's installed file without changing it."""
        verify_file(spec.path, lambda text: verify_text(text, spec))

    return run(specs, apply_spec, verify_spec)


def run_anchor_patcher(
    specs: Sequence[AnchorPatchSpec],
    verify_text: Callable[..., None],
) -> int:
    """Run an anchor patcher; a ``PENDING_`` digest defers only the hash pin."""
    return run_patcher(
        specs,
        anchor_patch_text,
        verify_text,
        verify_patched=lambda patched, spec: verify_text(
            patched, spec, allow_pending_hash="PENDING_" in spec.patched_sha256
        ),
    )
