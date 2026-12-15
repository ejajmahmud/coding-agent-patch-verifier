"""Unit tests for coding_agent_patch_verifier."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from coding_agent_patch_verifier import (
    PatchVerificationError,
    parse_unified_diff,
    verify_patch,
    verify_patch_in_tempdir,
)
from coding_agent_patch_verifier.cli import main


class TestCodingAgentPatchVerifier(unittest.TestCase):
    def test_valid_patch_and_fuzz_alignment(self) -> None:
        sources = {"pkg/calc.py": "# header\ndef mul(x, y):\n    return x * y\n"}
        # Deliberately shift @@ old_start by -1 to verify fuzz offset alignment
        diff = """--- a/pkg/calc.py
+++ b/pkg/calc.py
@@ -1,2 +1,3 @@
 def mul(x, y):
+    # multiply
     return x * y
"""
        rep = verify_patch(diff, sources, max_fuzz_offset=2)
        self.assertTrue(rep.is_valid)
        self.assertIn("pkg/calc.py", rep.patched_files)
        self.assertIn("# multiply", rep.patched_files["pkg/calc.py"])
        self.assertEqual(rep.blast_radius.lines_added, 1)
        self.assertEqual(rep.blast_radius.files_touched, 1)
        self.assertEqual(rep.issues[0].code, "HUNK_FUZZ_OFFSET")

    def test_python_ast_syntax_error_and_blast_radius_guard(self) -> None:
        sources = {"mod.py": "def ok():\n    return 1\n"}
        bad_diff = """--- a/mod.py
+++ b/mod.py
@@ -1,2 +1,2 @@
 def ok():
-    return 1
+    return (1 +
"""
        rep = verify_patch(bad_diff, sources, max_churn_lines=1)
        self.assertFalse(rep.is_valid)
        codes = {i.code for i in rep.issues}
        self.assertIn("PYTHON_AST_SYNTAX_ERROR", codes)
        self.assertIn("BLAST_RADIUS_CHURN_EXCEEDED", codes)
        with self.assertRaises(PatchVerificationError):
            verify_patch(bad_diff, sources, strict=True)

    def test_context_mismatch_and_new_file_creation(self) -> None:
        sources = {"a.py": "x = 1\n"}
        mismatch_diff = """--- a/a.py
+++ b/a.py
@@ -1,1 +1,1 @@
-x = 999
+x = 2
"""
        rep = verify_patch(mismatch_diff, sources)
        self.assertFalse(rep.is_valid)
        self.assertEqual(rep.issues[0].code, "HUNK_CONTEXT_MISMATCH")

        new_file_diff = """--- /dev/null
+++ b/b.py
@@ -0,0 +1,2 @@
+def hi():
+    return "ok"
"""
        rep2 = verify_patch(new_file_diff, sources)
        self.assertTrue(rep2.is_valid)
        self.assertIn("b.py", rep2.patched_files)

    def test_tempdir_verification_and_empty_diff_error(self) -> None:
        with self.assertRaises(PatchVerificationError):
            parse_unified_diff("")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "hello.py"
            p.write_text("print('a')\n", encoding="utf-8")
            diff = """--- a/hello.py
+++ b/hello.py
@@ -1,1 +1,1 @@
-print('a')
+print('b')
"""
            rep = verify_patch_in_tempdir(diff, tmp)
            self.assertTrue(rep.is_valid)
            self.assertEqual(p.read_text(encoding="utf-8"), "print('a')\n")

    def test_cli_demo_and_missing_file_error(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--demo"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["report"]["blast_radius"]["lines_added"], 2)

        err = io.StringIO()
        with redirect_stderr(err):
            fail_code = main(["--diff-file", "does_not_exist_12345.patch"])
        self.assertEqual(fail_code, 1)


if __name__ == "__main__":
    unittest.main()
