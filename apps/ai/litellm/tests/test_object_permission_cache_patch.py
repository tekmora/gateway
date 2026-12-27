import importlib.util
import sys
import unittest
from pathlib import Path


PATCHER_PATH = Path(__file__).parents[1] / "patch_object_permission_cache.py"
# Patchers import their shared helpers from patch_support.py beside them.
sys.path.insert(0, str(PATCHER_PATH.parent))
MODULE_SPEC = importlib.util.spec_from_file_location(
    "patch_object_permission_cache", PATCHER_PATH
)
assert MODULE_SPEC is not None and MODULE_SPEC.loader is not None
PATCHER = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = PATCHER
MODULE_SPEC.loader.exec_module(PATCHER)


FIXTURE_SOURCE = '''async def handle_update_object_permission_common():
    created_object_permission_row = await repository.table.upsert()

    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    return created_object_permission_row.object_permission_id
'''

FIXTURE_EXPECTED = '''async def handle_update_object_permission_common():
    created_object_permission_row = await repository.table.upsert()

    verbose_proxy_logger.debug("created_object_permission_row: %s", created_object_permission_row)

    from litellm.proxy.proxy_server import user_api_key_cache

    await invalidate_cached_object_permissions(
        (existing_object_permission_id, created_object_permission_row.object_permission_id),
        user_api_key_cache,
    )
    return created_object_permission_row.object_permission_id
'''


def _fixture_spec() -> "PATCHER.PatchSpec":
    return PATCHER.PatchSpec(
        path="fixture.py",
        original_sha256=PATCHER.sha256_text(FIXTURE_SOURCE),
        patched_sha256=PATCHER.sha256_text(FIXTURE_EXPECTED),
        replacements=PATCHER.OBJECT_PERMISSION_UTILS_SPEC.replacements,
    )


class ObjectPermissionCachePatchTests(unittest.TestCase):
    def test_patch_rejects_unreviewed_source(self):
        spec = PATCHER.PatchSpec(
            path="fixture.py",
            original_sha256="0" * 64,
            patched_sha256="1" * 64,
            replacements=(("old", "new"),),
        )
        with self.assertRaisesRegex(RuntimeError, "unreviewed upstream bytes"):
            PATCHER.patch_text("old", spec)

    def test_patch_rejects_ambiguous_anchor(self):
        source = "old old"
        spec = PATCHER.PatchSpec(
            path="fixture.py",
            original_sha256=PATCHER.sha256_text(source),
            patched_sha256="1" * 64,
            replacements=(("old", "new"),),
        )
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            PATCHER.patch_text(source, spec)

    def test_patch_centralizes_exact_cache_invalidation(self):
        """Require upstream invalidation for each affected permission key."""
        spec = _fixture_spec()
        self.assertNotIn("invalidate_cached_object_permissions", FIXTURE_SOURCE)
        patched = PATCHER.patch_text(FIXTURE_SOURCE, spec)
        PATCHER.verify_text(patched, spec)
        self.assertEqual(FIXTURE_EXPECTED, patched)
        self.assertIn("existing_object_permission_id, created_object_permission_row.object_permission_id", patched)
        self.assertIn("await invalidate_cached_object_permissions(", patched)
        self.assertIn(
            "management_helpers/object_permission_utils.py",
            PATCHER.OBJECT_PERMISSION_UTILS_SPEC.path,
        )

    def test_verify_rejects_missing_invalidation_marker(self):
        spec = _fixture_spec()
        with self.assertRaisesRegex(RuntimeError, "invalidation missing"):
            PATCHER.verify_text(FIXTURE_SOURCE, spec, allow_pending_hash=True)


if __name__ == "__main__":
    unittest.main()
