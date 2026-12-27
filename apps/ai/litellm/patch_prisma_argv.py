#!/usr/bin/env python3
"""Fail-closed LiteLLM v1.99.1 Prisma argv patch.

Prisma reads the datasource URL through DATABASE_URL in the child environment.
The URL must never be appended to a command-line argument.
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


CHECK_MIGRATION_PATH: Final = (
    "/app/.venv/lib/python3.13/site-packages/"
    "litellm/proxy/db/check_migration.py"
)
PROXY_EXTRAS_PATH: Final = (
    "/app/.venv/lib/python3.13/site-packages/litellm_proxy_extras/utils.py"
)


CHECK_MIGRATION_SPEC: Final = PatchSpec(
    path=CHECK_MIGRATION_PATH,
    original_sha256="bea83fc6429c3c906da5fd3f449889d901fea37309daf9f00f79bb0d90d11f32",
    patched_sha256="eede11bf00fb048b82ac5a05dbe76391e6f392383d07497ebb0dda4f0f3434b4",
    replacements=(
        (
            '''    try:\n        result: Final = subprocess.run(\n            [\n''',
            '''    try:\n        prisma_env = os.environ.copy()\n        prisma_env["DATABASE_URL"] = db_url\n        result: Final = subprocess.run(\n            [\n''',
        ),
        (
            '''                "--from-url",\n                db_url,\n                "--to-schema-datamodel",\n''',
            '''                "--from-schema-datasource",\n                "./schema.prisma",\n                "--to-schema-datamodel",\n''',
        ),
        (
            '''            text=True,\n            check=True,\n        )\n''',
            '''            text=True,\n            check=True,\n            env=prisma_env,\n        )\n''',
        ),
    ),
)


PROXY_EXTRAS_SPEC: Final = PatchSpec(
    path=PROXY_EXTRAS_PATH,
    original_sha256="ba971666b354c007e8793902c1e5907f4f93f4187f70251620f37cff60f124e4",
    patched_sha256="6dd29cead503bc8f23fac26aa13f54f20c4ad8c68c3eb3f4f6538afe2994ccab",
    replacements=(
        (
            '''                    "--to-url",\n                    database_url,\n                    "--script",\n''',
            '''                    "--to-schema-datasource",\n                    schema_path,\n                    "--script",\n''',
        ),
        (
            '''        diff_url = os.getenv("DIRECT_URL") or database_url\n\n        diff_dir = Path(tempfile.mkdtemp(prefix="litellm_migration_diff_"))\n''',
            '''        diff_url = os.getenv("DIRECT_URL") or database_url\n        prisma_env = _get_prisma_env()\n        prisma_env["DATABASE_URL"] = diff_url\n\n        diff_dir = Path(tempfile.mkdtemp(prefix="litellm_migration_diff_"))\n''',
        ),
        (
            '''                        "--from-url",\n                        diff_url,\n                        "--to-schema-datamodel",\n''',
            '''                        "--from-schema-datasource",\n                        schema_path,\n                        "--to-schema-datamodel",\n''',
        ),
        (
            '''                    stdout=f,\n                    env=_get_prisma_env(),\n                )\n''',
            '''                    stdout=f,\n                    env=prisma_env,\n                )\n''',
        ),
    ),
)


SPECS: Final = (CHECK_MIGRATION_SPEC, PROXY_EXTRAS_SPEC)
FORBIDDEN_ARGV_MARKERS: Final = (
    '"--from-url",\n                db_url',
    '"--to-url",\n                    database_url',
    '"--from-url",\n                        diff_url',
)


patch_text = anchor_patch_text


def forbid_argv_database_url(text: str, spec: PatchSpec) -> None:
    """Refuse a result that still passes a database URL in Prisma argv."""
    for marker in FORBIDDEN_ARGV_MARKERS:
        if marker in text:
            raise RuntimeError(f"database URL remains in Prisma argv at {spec.path}")


def verify_text(text: str, spec: PatchSpec, *, allow_pending_hash: bool = False) -> None:
    """Check a patched Prisma caller against its pin and the argv rule."""
    verify_result(
        text,
        spec,
        lambda patched: forbid_argv_database_url(patched, spec),
        allow_pending_hash=allow_pending_hash,
    )


def main() -> int:
    """Run the ``apply``/``verify`` command line over both Prisma specs."""
    return run_anchor_patcher(SPECS, verify_text)


if __name__ == "__main__":
    raise SystemExit(main())
