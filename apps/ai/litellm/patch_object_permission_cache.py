#!/usr/bin/env python3
"""Fail-closed LiteLLM v1.99.1 object-permission cache patch.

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
    original_sha256="d3f51367f2366d8c3046e4dc61437e2c83f25351990363c4be77e041a11c58c7",
    patched_sha256="c3079657b1fb3f0b8bd03cfec214fc0aa14aec369b62b3f3eccddffe012b742a",
    replacements=(
        (
            '''    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    return created_object_permission_row.object_permission_id
''',
            '''    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    from litellm.proxy.common_utils.user_api_key_cache import (
        object_permission_cache_key,
    )
    from litellm.proxy.proxy_server import user_api_key_cache

    await user_api_key_cache.async_delete_cache(
        key=object_permission_cache_key(
            created_object_permission_row.object_permission_id
        )
    )
    return created_object_permission_row.object_permission_id
''',
        ),
    ),
)


SPECS: Final = (OBJECT_PERMISSION_UTILS_SPEC,)
REQUIRED_MARKERS: Final = (
    "from litellm.proxy.common_utils.user_api_key_cache import (\n"
    "        object_permission_cache_key,",
    "await user_api_key_cache.async_delete_cache(\n"
    "        key=object_permission_cache_key(",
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
