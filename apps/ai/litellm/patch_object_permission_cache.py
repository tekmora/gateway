#!/usr/bin/env python3
"""Fail-closed LiteLLM v1.115.1 object-permission cache patch.

The shared object-permission upsert helper serves multiple management object
types. Invalidate its exact authorization-cache row only after a successful
upsert so every caller observes the new row through the same cache protocol.
"""

from __future__ import annotations

from typing import Final

from patch_support import (
    AnchorPatchSpec,
    anchor_patch_text,
    run_anchor_patcher,
    sha256_text,
    verify_result,
)


PatchSpec = AnchorPatchSpec


OBJECT_PERMISSION_UTILS_PATH: Final = (
    "/app/.venv/lib/python3.13/site-packages/"
    "litellm/proxy/management_helpers/object_permission_utils.py"
)


OBJECT_PERMISSION_UTILS_SPEC: Final = PatchSpec(
    path=OBJECT_PERMISSION_UTILS_PATH,
    original_sha256="90ecd581b44d9f73392aa60a1f39d6830093d6460d07c6e80b34cf17b1c29459",
    patched_sha256="be1538cb7eda280286673acbaa9944f1cb2ff68f4ac3399e76455b80a6e56767",
    replacements=(
        (
            '''    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    return created_object_permission_row.object_permission_id
''',
            '''    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    from litellm.proxy.proxy_server import user_api_key_cache

    await invalidate_cached_object_permissions(
        (existing_object_permission_id, created_object_permission_row.object_permission_id),
        user_api_key_cache,
    )
    return created_object_permission_row.object_permission_id
''',
        ),
    ),
)


SPECS: Final = (OBJECT_PERMISSION_UTILS_SPEC,)
REQUIRED_MARKERS: Final = (
    "await invalidate_cached_object_permissions(",
    "(existing_object_permission_id, created_object_permission_row.object_permission_id),",
)


patch_text = anchor_patch_text


def require_cache_invalidation(text: str, spec: PatchSpec) -> None:
    """Refuse a result that does not invalidate the cached permission row."""
    for marker in REQUIRED_MARKERS:
        if marker not in text:
            raise RuntimeError(
                f"object-permission cache invalidation missing at {spec.path}"
            )


def verify_text(text: str, spec: PatchSpec, *, allow_pending_hash: bool = False) -> None:
    """Check a patched permission helper against its pin and markers."""
    verify_result(
        text,
        spec,
        lambda patched: require_cache_invalidation(patched, spec),
        allow_pending_hash=allow_pending_hash,
    )


def main() -> int:
    """Run the ``apply``/``verify`` command line over the permission-cache spec."""
    return run_anchor_patcher(SPECS, verify_text)


if __name__ == "__main__":
    raise SystemExit(main())
