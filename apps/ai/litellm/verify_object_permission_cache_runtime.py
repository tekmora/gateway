#!/usr/bin/env python3
"""Exercise centralized object-permission cache invalidation without services."""

from __future__ import annotations

import asyncio
import sys
import types
from types import SimpleNamespace
from unittest.mock import patch

from litellm.proxy.management_helpers import object_permission_utils as opu


class RecordingCache:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def async_delete_cache(self, key: str) -> None:
        self.deleted.append(key)


class RecordingTable:
    def __init__(self, *, fail_upsert: bool = False) -> None:
        self.fail_upsert = fail_upsert
        self.upserts: list[dict] = []

    async def find_unique(self, **_kwargs):
        return None

    async def upsert(self, **kwargs):
        self.upserts.append(kwargs)
        if self.fail_upsert:
            raise RuntimeError("synthetic upsert failure")
        return SimpleNamespace(
            object_permission_id=kwargs["where"]["object_permission_id"]
        )


class Repository:
    def __init__(self, table: RecordingTable) -> None:
        self.table = table


def _fake_proxy_server(cache: RecordingCache) -> types.ModuleType:
    """Supply the proxy caches without starting a server."""
    module = types.ModuleType("litellm.proxy.proxy_server")
    module.user_api_key_cache = cache
    module.proxy_config = SimpleNamespace(cache_invalidation=None)
    return module


def _run(
    cache: RecordingCache,
    table: RecordingTable,
    data_json: dict,
    existing_object_permission_id: str | None,
):
    repository = Repository(table)
    with (
        patch.object(opu, "ObjectPermissionRepository", return_value=repository),
        patch.dict(
            sys.modules,
            {"litellm.proxy.proxy_server": _fake_proxy_server(cache)},
        ),
    ):
        return asyncio.run(
            opu.handle_update_object_permission_common(
                data_json=data_json,
                existing_object_permission_id=existing_object_permission_id,
                prisma_client=object(),
            )
        )


def verify_successful_update_evicts_exact_key() -> None:
    cache = RecordingCache()
    table = RecordingTable()
    result = _run(
        cache,
        table,
        {"object_permission": {"mcp_servers": ["synthetic-server"]}},
        "op-synthetic",
    )
    if result != "op-synthetic":
        raise AssertionError(f"unexpected object permission result: {result!r}")
    if len(table.upserts) != 1:
        raise AssertionError(f"expected one upsert, got {len(table.upserts)}")
    if cache.deleted != ["object_permission_id:op-synthetic"]:
        raise AssertionError(f"expected one exact eviction, got {cache.deleted}")


def verify_non_object_update_evicts_nothing() -> None:
    cache = RecordingCache()
    table = RecordingTable()
    result = _run(cache, table, {"max_budget": 10}, "op-unrelated")
    if result is not None:
        raise AssertionError(f"non-object update returned {result!r}")
    if table.upserts or cache.deleted:
        raise AssertionError("non-object update performed an upsert or cache eviction")


def verify_failed_upsert_does_not_invalidate() -> None:
    cache = RecordingCache()
    table = RecordingTable(fail_upsert=True)
    try:
        _run(
            cache,
            table,
            {"object_permission": {"mcp_servers": ["synthetic-server"]}},
            "op-synthetic",
        )
    except RuntimeError as error:
        if str(error) != "synthetic upsert failure":
            raise
    else:
        raise AssertionError("failed upsert did not propagate")
    if cache.deleted:
        raise AssertionError(f"failed upsert claimed invalidation: {cache.deleted}")


def main() -> int:
    verify_successful_update_evicts_exact_key()
    verify_non_object_update_evicts_nothing()
    verify_failed_upsert_does_not_invalidate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
