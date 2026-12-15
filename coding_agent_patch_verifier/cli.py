"""CLI entrypoint for coding-agent-patch-verifier."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import PatchVerificationError, verify_patch, verify_patch_in_tempdir


DEMO_SOURCES = {
    "src/calculator.py": "def divide(a: float, b: float) -> float:\n    return a / b\n",
}

DEMO_DIFF = """--- a/src/calculator.py
+++ b/src/calculator.py
@@ -1,2 +1,4 @@
 def divide(a: float, b: float) -> float:
+    if b == 0:
+        raise ValueError("Cannot divide by zero")
     return a / b
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="coding-agent-patch-verifier",
        description="Verify agent unified diffs for hunk alignment, Python AST validity, and blast radius.",
    )
    parser.add_argument("--diff-file", default=None, help="Path to unified diff file")
    parser.add_argument("--repo-dir", default=None, help="Repository root directory for temp-copy verification")
    parser.add_argument("--max-files", type=int, default=10, help="Maximum allowed touched files")
    parser.add_argument("--max-churn", type=int, default=300, help="Maximum allowed changed lines")
    parser.add_argument("--max-fuzz", type=int, default=3, help="Maximum hunk line fuzz offset")
    parser.add_argument("--demo", action="store_true", help="Run built-in patch verification demo")
    args = parser.parse_args(argv)

    try:
        if args.diff_file:
            diff_text = Path(args.diff_file).read_text(encoding="utf-8")
            if args.repo_dir:
                report = verify_patch_in_tempdir(
                    diff_text,
                    args.repo_dir,
                    max_fuzz_offset=args.max_fuzz,
                    max_files=args.max_files,
                    max_churn_lines=args.max_churn,
                )
            else:
                report = verify_patch(
                    diff_text,
                    DEMO_SOURCES,
                    max_fuzz_offset=args.max_fuzz,
                    max_files=args.max_files,
                    max_churn_lines=args.max_churn,
                )
        elif args.demo or args.diff_file is None:
            report = verify_patch(
                DEMO_DIFF,
                DEMO_SOURCES,
                max_fuzz_offset=args.max_fuzz,
                max_files=args.max_files,
                max_churn_lines=args.max_churn,
            )

        out = {
            "status": "ok" if report.is_valid else "rejected",
            "report": report.to_dict(),
        }
        print(json.dumps(out, indent=2))
        return 0 if report.is_valid else 1
    except (PatchVerificationError, OSError) as exc:
        code = getattr(exc, "code", "CLI_ERROR")
        print(json.dumps({"status": "error", "code": code, "message": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
