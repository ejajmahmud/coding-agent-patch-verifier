"""Coding Agent Patch Verifier: in-memory unified diff applier, AST validator, and blast-radius guard."""
from .core import (
    BlastRadiusMetrics,
    DiffHunk,
    FilePatch,
    PatchIssue,
    PatchVerificationError,
    PatchVerificationReport,
    parse_unified_diff,
    verify_patch,
    verify_patch_in_tempdir,
)

__version__ = "0.1.0"
__all__ = [
    "BlastRadiusMetrics",
    "DiffHunk",
    "FilePatch",
    "PatchIssue",
    "PatchVerificationError",
    "PatchVerificationReport",
    "parse_unified_diff",
    "verify_patch",
    "verify_patch_in_tempdir",
]
