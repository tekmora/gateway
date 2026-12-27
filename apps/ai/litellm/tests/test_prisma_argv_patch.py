import importlib.util
import sys
import unittest
from pathlib import Path


PATCHER_PATH = Path(__file__).parents[1] / "patch_prisma_argv.py"
# Patchers import their shared helpers from patch_support.py beside them.
sys.path.insert(0, str(PATCHER_PATH.parent))
MODULE_SPEC = importlib.util.spec_from_file_location("patch_prisma_argv", PATCHER_PATH)
assert MODULE_SPEC is not None and MODULE_SPEC.loader is not None
PATCHER = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = PATCHER
MODULE_SPEC.loader.exec_module(PATCHER)


class PrismaArgvPatchTests(unittest.TestCase):
    def test_rejects_url_arguments_independent_of_layout(self):
        """Detect credentials in compact, multiline and joined Prisma options."""
        for flag in ("--from-url", "--to-url"):
            for args in (f"'{flag}', value", f'"{flag}",\n    value', f'"{flag}=value"'):
                with self.subTest(args=args), self.assertRaisesRegex(RuntimeError, "database URL remains"):
                    PATCHER.forbid_argv_database_url(f"run([{args}])", PATCHER.CHECK_MIGRATION_SPEC)
        PATCHER.forbid_argv_database_url('run(["--from-schema-datasource", schema])', PATCHER.CHECK_MIGRATION_SPEC)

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

    def test_patch_moves_secret_from_argv_to_environment(self):
        source = '''import os\nimport subprocess\ndef run(db_url):\n    result = subprocess.run(["tool", "--from-url", db_url], check=True)\n    return result\n'''
        expected = '''import os\nimport subprocess\ndef run(db_url):\n    env = os.environ.copy()\n    env["DATABASE_URL"] = db_url\n    result = subprocess.run(["tool", "--from-schema-datasource", "schema.prisma"], check=True, env=env)\n    return result\n'''
        spec = PATCHER.PatchSpec(
            path="fixture.py",
            original_sha256=PATCHER.sha256_text(source),
            patched_sha256=PATCHER.sha256_text(expected),
            replacements=(
                (
                    '    result = subprocess.run(["tool", "--from-url", db_url], check=True)\n',
                    '    env = os.environ.copy()\n    env["DATABASE_URL"] = db_url\n    result = subprocess.run(["tool", "--from-schema-datasource", "schema.prisma"], check=True, env=env)\n',
                ),
            ),
        )
        patched = PATCHER.patch_text(source, spec)
        PATCHER.verify_text(patched, spec)
        self.assertEqual(expected, patched)
        self.assertNotIn('"--from-url", db_url', patched)
        self.assertIn('env["DATABASE_URL"] = db_url', patched)


if __name__ == "__main__":
    unittest.main()
