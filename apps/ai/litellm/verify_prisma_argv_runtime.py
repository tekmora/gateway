#!/usr/bin/env python3
"""Exercise patched Prisma calls with synthetic URLs and no database.

Mocks verify the environment hand-off. A temporary executable then captures its
own ``/proc/self/cmdline`` so the same installed call paths are also proven
against a real child process without reading any process environment.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from litellm.proxy.db import check_migration
from litellm_proxy_extras import utils as proxy_extras


DATABASE_SENTINEL = "postgresql://sentinel-user:sentinel-pass@invalid/db"
DIRECT_SENTINEL = "postgresql://direct-user:direct-pass@invalid/db"
PRISMA_WRAPPER = """#!/app/.venv/bin/python
from pathlib import Path

capture = Path(__file__).with_name("observed-argv")
with capture.open("ab") as stream:
    stream.write(Path("/proc/self/cmdline").read_bytes())
    stream.write(b"\\n")
"""


def fake_run(calls):
    def run(args, **kwargs):
        calls.append((tuple(str(arg) for arg in args), kwargs))
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    return run


def assert_env_only(calls, sentinel: str, flag: str) -> None:
    matching = [(args, kwargs) for args, kwargs in calls if flag in args]
    if len(matching) != 1:
        raise AssertionError(f"expected one {flag} call, got {len(matching)}")
    args, kwargs = matching[0]
    if sentinel in args or any("postgresql://" in arg for arg in args):
        raise AssertionError("database URL reached child argv")
    if kwargs.get("env", {}).get("DATABASE_URL") != sentinel:
        raise AssertionError("database URL was not passed through child environment")


def install_prisma_wrapper(directory: Path) -> tuple[Path, Path]:
    wrapper = directory / "prisma"
    capture = directory / "observed-argv"
    wrapper.write_text(PRISMA_WRAPPER)
    wrapper.chmod(0o755)
    return wrapper, capture


def observed_argv(capture: Path) -> list[tuple[str, ...]]:
    calls = []
    for record in capture.read_bytes().splitlines():
        arguments = tuple(
            value.decode(errors="strict") for value in record.split(b"\0") if value
        )
        calls.append(arguments)
    return calls


def assert_real_child_argv(capture: Path, flag: str) -> None:
    calls = observed_argv(capture)
    matching = [args for args in calls if flag in args]
    if len(matching) != 1:
        raise AssertionError(f"expected one real child {flag} call, got {len(matching)}")
    for args in calls:
        if any(
            marker in argument
            for argument in args
            for marker in (DATABASE_SENTINEL, DIRECT_SENTINEL, "postgresql://")
        ):
            raise AssertionError("database URL reached real child argv")


def verify_schema_check() -> None:
    """Keep database credentials in the environment during schema checks."""
    calls = []
    with patch.object(proxy_extras.prisma_toolchain, "run_prisma", side_effect=fake_run(calls)):
        check_migration.check_prisma_schema_diff_helper(DATABASE_SENTINEL)
    assert_env_only(calls, DATABASE_SENTINEL, "--from-schema-datasource")


def verify_baseline() -> None:
    """Verify baseline creation uses the schema datasource."""
    calls = []
    with tempfile.TemporaryDirectory() as temporary:
        schema = Path(temporary) / "schema.prisma"
        schema.write_text(
            'datasource client {\n  provider = "postgresql"\n'
            '  url = env("DATABASE_URL")\n}\n'
        )
        with (
            patch.dict(os.environ, {"DATABASE_URL": DATABASE_SENTINEL}, clear=False),
            patch.object(
                proxy_extras.ProxyExtrasDBManager,
                "_get_prisma_dir",
                return_value=temporary,
            ),
            patch.object(
                proxy_extras.prisma_toolchain,
                "run_prisma",
                side_effect=fake_run(calls),
            ),
        ):
            if not proxy_extras.ProxyExtrasDBManager._create_baseline_migration(
                str(schema)
            ):
                raise AssertionError("synthetic baseline did not complete")
    assert_env_only(calls, DATABASE_SENTINEL, "--to-schema-datasource")


def verify_recovery_diff() -> None:
    """Check recovery uses the direct URL without putting it in argv."""
    calls = []
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        migrations = root / "migrations"
        migrations.mkdir()
        schema = root / "schema.prisma"
        schema.write_text(
            'datasource client {\n  provider = "postgresql"\n'
            '  url = env("DATABASE_URL")\n}\n'
        )
        with (
            patch.dict(
                os.environ,
                {
                    "DATABASE_URL": DATABASE_SENTINEL,
                    "DIRECT_URL": DIRECT_SENTINEL,
                },
                clear=False,
            ),
            patch.object(
                proxy_extras.prisma_toolchain,
                "run_prisma",
                side_effect=fake_run(calls),
            ),
        ):
            proxy_extras.ProxyExtrasDBManager._resolve_all_migrations(
                str(migrations), str(schema), mark_all_applied=False
            )
    assert_env_only(calls, DIRECT_SENTINEL, "--from-schema-datasource")


def verify_real_schema_check() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _, capture = install_prisma_wrapper(root)
        with patch.dict(
            os.environ,
            {
                "PATH": f"{root}:{os.environ['PATH']}",
                "PRISMA_OFFLINE_MODE": "false",
            },
            clear=False,
        ):
            check_migration.check_prisma_schema_diff_helper(DATABASE_SENTINEL)
        assert_real_child_argv(capture, "--from-schema-datasource")


def verify_real_baseline() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _, capture = install_prisma_wrapper(root)
        schema = root / "schema.prisma"
        schema.write_text(
            'datasource client {\n  provider = "postgresql"\n'
            '  url = env("DATABASE_URL")\n}\n'
        )
        with (
            patch.dict(
                os.environ,
                {
                    "DATABASE_URL": DATABASE_SENTINEL,
                    "PATH": f"{root}:{os.environ['PATH']}",
                    "PRISMA_OFFLINE_MODE": "false",
                },
                clear=False,
            ),
            patch.object(
                proxy_extras.ProxyExtrasDBManager,
                "_get_prisma_dir",
                return_value=temporary,
            ),
        ):
            if not proxy_extras.ProxyExtrasDBManager._create_baseline_migration(
                str(schema)
            ):
                raise AssertionError("real-child baseline did not complete")
        assert_real_child_argv(capture, "--to-schema-datasource")


def verify_real_recovery_diff() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _, capture = install_prisma_wrapper(root)
        migrations = root / "migrations"
        migrations.mkdir()
        schema = root / "schema.prisma"
        schema.write_text(
            'datasource client {\n  provider = "postgresql"\n'
            '  url = env("DATABASE_URL")\n}\n'
        )
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": DATABASE_SENTINEL,
                "DIRECT_URL": DIRECT_SENTINEL,
                "PATH": f"{root}:{os.environ['PATH']}",
                "PRISMA_OFFLINE_MODE": "false",
            },
            clear=False,
        ):
            proxy_extras.ProxyExtrasDBManager._resolve_all_migrations(
                str(migrations), str(schema), mark_all_applied=False
            )
        assert_real_child_argv(capture, "--from-schema-datasource")


def main() -> int:
    verify_schema_check()
    verify_baseline()
    verify_recovery_diff()
    verify_real_schema_check()
    verify_real_baseline()
    verify_real_recovery_diff()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
