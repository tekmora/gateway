#!/usr/bin/env python3
"""Apply the source-bound LiteLLM v1.99.1 candidate token-limit patch."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from patch_support import (
    require_original,
    run_patcher,
    sha256_text,
    verify_result,
)


@dataclass(frozen=True)
class PatchSpec:
    path: str
    patch_path: Path
    original_sha256: str
    patched_sha256: str
    required_markers: tuple[str, ...]


PACKAGE_ROOT: Final = "/app/.venv/lib/python3.13/site-packages/litellm"
PATCH_ROOT: Final = Path(__file__).resolve().parent / "patches" / "v1.99.1"
HUNK_HEADER: Final = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?\n?$"
)


CONFIG_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router_strategy/complexity_router/config.py",
    patch_path=PATCH_ROOT / "candidate-config.patch",
    original_sha256="01f32b0b1fbfd763a0e6f4f101477f3233ed1e6838182978d3774bad33df4b7f",
    patched_sha256="fc2555ec23a76bd2fc4b52e7dfd6ae3ba1258281f8c4b9ab795c97defa96a144",
    required_markers=("candidate_token_limit_filter: bool = Field(",),
)

COMPLEXITY_ROUTER_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router_strategy/complexity_router/complexity_router.py",
    patch_path=PATCH_ROOT / "candidate-complexity-router.patch",
    original_sha256="a43b914e5c58f6132562746234037fdc7d84b8e1ba171ec420282192bd562b79",
    patched_sha256="59241d63c09959a34820659cd3e5564be487c3dc55847f71d568c056c658950f",
    required_markers=(
        "class CandidateTokenDemand(NamedTuple):",
        "def _filter_candidate_models(",
        'metadata["complexity_router_candidate_token_filter"]',
        "candidate_token_limit_filter",
    ),
)

PHYSICAL_ROUTER_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router.py",
    patch_path=PATCH_ROOT / "candidate-router.patch",
    original_sha256="7df99b1be17f1c05c7f7a40f99c1283ba2968151ce52bcc7f50f068550a06d67",
    patched_sha256="0469d96d1edee28ae2d1e01d909ef14104bc0a17e4c0c70ab7fa3ad6b4410c8e",
    required_markers=(
        "def _complexity_router_candidate_filter_was_applied(",
        "candidate token-limit filtering could not verify the physical deployment",
        "Requested={requested_output_tokens}",
    ),
)

SPECS: Final = (CONFIG_SPEC, COMPLEXITY_ROUTER_SPEC, PHYSICAL_ROUTER_SPEC)


def _hunk_count(raw: str | None) -> int:
    return 1 if raw is None else int(raw)


def _apply_hunk_lines(
    source: list[str],
    delta: list[str],
    delta_index: int,
    source_index: int,
    output: list[str],
    label: str,
) -> tuple[int, int, int, int]:
    """Apply one hunk body; return the next indexes and the old/new line counts."""
    seen_old = 0
    seen_new = 0
    while delta_index < len(delta) and HUNK_HEADER.match(delta[delta_index]) is None:
        patch_line = delta[delta_index]
        if patch_line.startswith("\\ No newline at end of file"):
            delta_index += 1
            continue
        prefix = patch_line[:1]
        payload = patch_line[1:]
        if prefix in (" ", "-"):
            if source_index >= len(source) or source[source_index] != payload:
                raise RuntimeError(
                    f"unified-diff source mismatch in {label} at line {source_index + 1}"
                )
            seen_old += 1
            if prefix == " ":
                output.append(payload)
                seen_new += 1
            source_index += 1
        elif prefix == "+":
            output.append(payload)
            seen_new += 1
        else:
            raise RuntimeError(f"invalid unified-diff prefix in {label}: {prefix!r}")
        delta_index += 1
    return delta_index, source_index, seen_old, seen_new


def apply_unified_diff(text: str, patch_text: str, *, label: str) -> str:
    """Apply a text-only unified diff while verifying every source line."""
    source = text.splitlines(keepends=True)
    delta = patch_text.splitlines(keepends=True)
    output: list[str] = []
    source_index = 0
    delta_index = 0
    saw_hunk = False

    while delta_index < len(delta):
        line = delta[delta_index]
        match = HUNK_HEADER.match(line)
        if match is None:
            if not saw_hunk and line.startswith(("--- ", "+++ ")):
                delta_index += 1
                continue
            if saw_hunk or line.startswith(("@@", " ", "+", "-", "\\")):
                raise RuntimeError(f"unexpected unified-diff line in {label}: {line!r}")
            delta_index += 1
            continue

        saw_hunk = True
        old_start, old_raw_count, _new_start, new_raw_count = match.groups()
        old_count = _hunk_count(old_raw_count)
        new_count = _hunk_count(new_raw_count)
        target_index = max(int(old_start) - 1, 0)
        if target_index < source_index:
            raise RuntimeError(f"overlapping or unsorted hunks in {label}")
        output.extend(source[source_index:target_index])
        source_index = target_index
        delta_index += 1
        delta_index, source_index, seen_old, seen_new = _apply_hunk_lines(
            source, delta, delta_index, source_index, output, label
        )

        if seen_old != old_count or seen_new != new_count:
            raise RuntimeError(
                f"unified-diff hunk count mismatch in {label}: "
                f"old {seen_old}/{old_count}, new {seen_new}/{new_count}"
            )

    if not saw_hunk:
        raise RuntimeError(f"no unified-diff hunks found in {label}")
    output.extend(source[source_index:])
    return "".join(output)


def patch_text(text: str, spec: PatchSpec, patch_content: str | None = None) -> str:
    """Apply the reviewed unified diff for ``spec`` to its pinned upstream source."""
    require_original(text, spec.path, spec.original_sha256)
    delta = spec.patch_path.read_text() if patch_content is None else patch_content
    return apply_unified_diff(text, delta, label=str(spec.patch_path))


def require_candidate_filter(text: str, spec: PatchSpec) -> None:
    """Refuse a result that lacks any candidate token-limit filter marker."""
    for marker in spec.required_markers:
        if marker not in text:
            raise RuntimeError(f"candidate token-limit filter missing at {spec.path}")


def verify_text(text: str, spec: PatchSpec) -> None:
    """Check a patched candidate-filter file against its pin and markers."""
    verify_result(text, spec, lambda patched: require_candidate_filter(patched, spec))


def main() -> int:
    """Run the ``apply``/``verify`` command line over every candidate-filter spec."""
    return run_patcher(SPECS, patch_text, verify_text)


if __name__ == "__main__":
    raise SystemExit(main())
