#!/usr/bin/env python3
"""Apply the source-bound LiteLLM v1.115.1 candidate token-limit patch."""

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
PATCH_ROOT: Final = Path(__file__).resolve().parent / "patches" / "v1.115.1"
HUNK_HEADER: Final = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?\n?$"
)


CONFIG_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router_strategy/complexity_router/config.py",
    patch_path=PATCH_ROOT / "candidate-config.patch",
    original_sha256="c664e39c4eb7ba1be9fe20f5cd13438c64aa972bc113f6b49abab653d7579049",
    patched_sha256="57cb8af4c3baa2a900bec57b5bbdda518eb0ca99970a94c1b2a37f27cecc941f",
    required_markers=("candidate_token_limit_filter: bool = Field(",),
)

COMPLEXITY_ROUTER_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router_strategy/complexity_router/complexity_router.py",
    patch_path=PATCH_ROOT / "candidate-complexity-router.patch",
    original_sha256="989966e70fdacfab25132afe9186580331503d54cae1ec0cf8aeaf40722bce32",
    patched_sha256="79ef77216d09edfdbf8f1945930c9ed8a5aa05379de56a720ef52bafdf865c07",
    required_markers=(
        "class CandidateTokenDemand(NamedTuple):",
        "def _filter_candidate_models(",
        'metadata["complexity_router_candidate_token_filter"]',
        "candidate_token_limit_filter",
    ),
)

PHYSICAL_ROUTER_SPEC: Final = PatchSpec(
    path=f"{PACKAGE_ROOT}/router_rust/steps/precall.py",
    patch_path=PATCH_ROOT / "candidate-router.patch",
    original_sha256="ac5e6acf93d8bac06fec29bb9b431b9d921e9c66981cc1cdccb5b94ab9161f32",
    patched_sha256="e8ede85dc76a29c333d017d450ab2560fd915561280735b11e3e4306022a9a07",
    required_markers=(
        "def _complexity_router_candidate_filter_was_applied(",
        "candidate token-limit filtering could not verify the physical deployment",
        "strict_rejection",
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
