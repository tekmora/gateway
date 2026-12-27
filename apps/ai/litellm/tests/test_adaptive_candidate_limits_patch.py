from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path


PATCHER_PATH = (
    Path(__file__).parents[1] / "patch_adaptive_candidate_limits.py"
)
# Patchers import their shared helpers from patch_support.py beside them.
sys.path.insert(0, str(PATCHER_PATH.parent))
MODULE_SPEC = importlib.util.spec_from_file_location(
    "patch_adaptive_candidate_limits", PATCHER_PATH
)
assert MODULE_SPEC is not None and MODULE_SPEC.loader is not None
PATCHER = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = PATCHER
MODULE_SPEC.loader.exec_module(PATCHER)


class AdaptiveCandidateLimitsPatchTests(unittest.TestCase):
    def test_image_matches_reviewed_patch_and_client_version(self) -> None:
        """Reject drift between the image, patch inputs and CLI versions."""
        image_root = PATCHER_PATH.parent
        dockerfile = (image_root / "Dockerfile").read_text()
        reference = re.search(
            r"^FROM ghcr\.io/berriai/litellm:(v[0-9]+\.[0-9]+\.[0-9]+)@sha256:[0-9a-f]{64}$",
            dockerfile, re.MULTILINE,
        )
        self.assertIsNotNone(reference)
        version = reference.group(1)
        self.assertEqual(PATCHER.PATCH_ROOT.name, version)
        self.assertIn(f"COPY --chown=65532:65532 patches/{version}/", dockerfile)
        self.assertIn(f"LITELLM_DERIVATIVE_VERSION={version[1:]}-", dockerfile)
        root = image_root.parents[2]
        client = (root / "tools/cordana-litellmctl/client.go").read_text()
        self.assertRegex(client, rf'pinnedLiteLLMVersion\s+= "{re.escape(version)}"')
        for path in ("README.md", "docs/index.html", "tools/cordana-litellmctl/README.md"):
            with self.subTest(path=path):
                self.assertIn(version, (root / path).read_text())

    def test_patch_rejects_unreviewed_source(self) -> None:
        spec = PATCHER.PatchSpec(
            path="fixture.py",
            patch_path=Path("fixture.patch"),
            original_sha256="0" * 64,
            patched_sha256="1" * 64,
            required_markers=("new",),
        )
        with self.assertRaisesRegex(RuntimeError, "unreviewed upstream bytes"):
            PATCHER.patch_text("old", spec, "")

    def test_unified_diff_application_is_source_checked(self) -> None:
        source = "one\ntwo\nthree\n"
        patched = "one\nchanged\nthree\n"
        delta = """--- a/fixture.py
+++ b/fixture.py
@@ -1,3 +1,3 @@
 one
-two
+changed
 three
"""
        fixture = PATCHER.PatchSpec(
            path="fixture.py",
            patch_path=Path("fixture.patch"),
            original_sha256=PATCHER.sha256_text(source),
            patched_sha256=PATCHER.sha256_text(patched),
            required_markers=("changed",),
        )
        result = PATCHER.patch_text(source, fixture, delta)
        self.assertEqual(result, patched)
        PATCHER.verify_text(result, fixture)
        with self.assertRaisesRegex(RuntimeError, "source mismatch"):
            PATCHER.apply_unified_diff("one\ndrift\nthree\n", delta, label="fixture")

    def test_specs_bind_exact_v11151_runtime_paths(self) -> None:
        """Check that patches target the modules loaded by this image."""
        self.assertEqual(
            {spec.path for spec in PATCHER.SPECS},
            {
                "/app/.venv/lib/python3.13/site-packages/litellm/"
                "router_strategy/complexity_router/config.py",
                "/app/.venv/lib/python3.13/site-packages/litellm/"
                "router_strategy/complexity_router/complexity_router.py",
                "/app/.venv/lib/python3.13/site-packages/litellm/router_rust/steps/precall.py",
            },
        )
        self.assertEqual(len(PATCHER.SPECS), 3)
        self.assertEqual(
            len({spec.original_sha256 for spec in PATCHER.SPECS}),
            len(PATCHER.SPECS),
        )
        self.assertEqual(
            len({spec.patched_sha256 for spec in PATCHER.SPECS}),
            len(PATCHER.SPECS),
        )

    def test_verify_rejects_a_missing_runtime_marker(self) -> None:
        spec = PATCHER.PatchSpec(
            path="fixture.py",
            patch_path=Path("fixture.patch"),
            original_sha256=PATCHER.sha256_text("old"),
            patched_sha256=PATCHER.sha256_text("new"),
            required_markers=("candidate_token_limit_filter",),
        )
        with self.assertRaisesRegex(RuntimeError, "filter missing"):
            PATCHER.verify_text("new", spec)


if __name__ == "__main__":
    unittest.main()
