"""Positive, negative and boundary cases for the patchers' shared library."""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path


SUPPORT_PATH = Path(__file__).parents[1] / "patch_support.py"
MODULE_SPEC = importlib.util.spec_from_file_location("patch_support", SUPPORT_PATH)
assert MODULE_SPEC is not None and MODULE_SPEC.loader is not None
SUPPORT = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = SUPPORT
MODULE_SPEC.loader.exec_module(SUPPORT)

SOURCE = "a = 1\nANCHOR = 0\n"
PATCHED = "a = 1\nANCHOR = 2\n"


def anchor_spec(path: str, *, patched_sha256: str | None = None):
    """Build an anchor spec over the fixture source and its patched form."""
    return SUPPORT.AnchorPatchSpec(
        path=path,
        original_sha256=SUPPORT.sha256_text(SOURCE),
        patched_sha256=patched_sha256 or SUPPORT.sha256_text(PATCHED),
        replacements=(("ANCHOR = 0\n", "ANCHOR = 2\n"),),
    )


def no_check(_text: str) -> None:
    """Accept any text; stands in for a patcher's own safety check."""
    return None


class AnchorTests(unittest.TestCase):
    def test_single_anchor_is_replaced(self) -> None:
        """One anchor occurrence is replaced exactly once."""
        self.assertEqual(SUPPORT.anchor_patch_text(SOURCE, anchor_spec("f.py")), PATCHED)

    def test_unreviewed_source_is_refused(self) -> None:
        """Source bytes other than the pinned digest are refused."""
        with self.assertRaisesRegex(RuntimeError, "unreviewed upstream bytes at f.py"):
            SUPPORT.anchor_patch_text(SOURCE + "\n", anchor_spec("f.py"))

    def test_missing_and_repeated_anchors_are_refused(self) -> None:
        """Zero or two anchor occurrences are refused with the count."""
        for text, count in (("x\n", 0), ("ANCHOR = 0\nANCHOR = 0\n", 2)):
            with self.subTest(count=count), self.assertRaisesRegex(
                RuntimeError, f"expected one patch anchor at f.py, found {count}"
            ):
                SUPPORT.replace_anchors(text, "f.py", (("ANCHOR = 0\n", "y\n"),))


class VerifyTests(unittest.TestCase):
    def test_pinned_result_passes_and_runs_the_check(self) -> None:
        """A pinned result passes and reaches the patcher's own check."""
        seen: list[str] = []
        SUPPORT.verify_result(PATCHED, anchor_spec("f.py"), seen.append)
        self.assertEqual(seen, [PATCHED])

    def test_digest_mismatch_is_refused_unless_pending(self) -> None:
        """A digest mismatch fails unless the pin is still pending."""
        spec = anchor_spec("f.py", patched_sha256="0" * 64)
        with self.assertRaisesRegex(RuntimeError, "patched digest mismatch at f.py"):
            SUPPORT.verify_result(PATCHED, spec, no_check)
        SUPPORT.verify_result(PATCHED, spec, no_check, allow_pending_hash=True)

    def test_uncompilable_result_is_refused(self) -> None:
        """A result that does not compile is refused."""
        broken = "def (:\n"
        spec = anchor_spec("f.py", patched_sha256=SUPPORT.sha256_text(broken))
        with self.assertRaises(SyntaxError):
            SUPPORT.verify_result(broken, spec, no_check)


class CommandLineTests(unittest.TestCase):
    def setUp(self) -> None:
        """Create a fixture target file with a known mode."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.target = self.work / "target.py"
        self.target.write_text(SOURCE)
        os.chmod(self.target, 0o640)
        self.argv = sys.argv

    def tearDown(self) -> None:
        """Restore the process arguments the command line replaced."""
        sys.argv = self.argv

    def run_anchor(self, command: str, spec) -> int:
        """Run the anchor patcher command line over one spec."""
        sys.argv = ["patch", command]
        return SUPPORT.run_anchor_patcher(
            (spec,),
            lambda text, s, *, allow_pending_hash=False: SUPPORT.verify_result(
                text, s, no_check, allow_pending_hash=allow_pending_hash
            ),
        )

    def test_apply_then_verify_keeps_mode_and_leaves_no_temporary(self) -> None:
        """Apply then verify keeps the file mode and leaves no temporary file."""
        spec = anchor_spec(str(self.target))
        self.assertEqual(self.run_anchor("apply", spec), 0)
        self.assertEqual(self.run_anchor("verify", spec), 0)
        self.assertEqual(self.target.read_text(), PATCHED)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual([p.name for p in self.work.iterdir()], ["target.py"])

    def test_failed_check_writes_nothing(self) -> None:
        """A failed fresh-result check leaves the target untouched."""
        spec = anchor_spec(str(self.target), patched_sha256="0" * 64)
        with self.assertRaisesRegex(RuntimeError, "patched digest mismatch"):
            self.run_anchor("apply", spec)
        self.assertEqual(self.target.read_text(), SOURCE)

    def test_pending_digest_applies_but_never_verifies(self) -> None:
        """A pending pin may apply but can never pass verify."""
        spec = anchor_spec(str(self.target), patched_sha256="PENDING_" + "0" * 56)
        self.assertEqual(self.run_anchor("apply", spec), 0)
        self.assertEqual(self.target.read_text(), PATCHED)
        with self.assertRaisesRegex(RuntimeError, "patched digest mismatch"):
            self.run_anchor("verify", spec)

    def test_plain_patcher_refuses_a_pending_digest_on_apply(self) -> None:
        """Without ``verify_patched``, apply uses the strict check and writes nothing."""
        spec = anchor_spec(str(self.target), patched_sha256="PENDING_" + "0" * 56)
        sys.argv = ["patch", "apply"]
        with self.assertRaisesRegex(RuntimeError, "patched digest mismatch"):
            SUPPORT.run_patcher(
                (spec,),
                SUPPORT.anchor_patch_text,
                lambda text, s: SUPPORT.verify_result(text, s, no_check),
            )
        self.assertEqual(self.target.read_text(), SOURCE)

    def test_unknown_command_is_refused(self) -> None:
        """A command other than apply or verify is refused."""
        with self.assertRaises(SystemExit):
            self.run_anchor("rollback", anchor_spec(str(self.target)))


if __name__ == "__main__":
    unittest.main()
