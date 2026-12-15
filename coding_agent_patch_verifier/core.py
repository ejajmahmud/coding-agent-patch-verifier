"""Core unified diff parser, context aligner, Python AST checker, and blast-radius analyzer."""
import ast
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PatchVerificationError(Exception):
    """Raised when diff parsing fails or strict patch verification rejects a patch."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DiffHunk:
    """Single @@ hunk inside a unified diff."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: Tuple[str, ...]


@dataclass(frozen=True)
class FilePatch:
    """Parsed patch operations for one file."""

    old_path: str
    new_path: str
    hunks: Tuple[DiffHunk, ...]
    is_new_file: bool = False
    is_deleted_file: bool = False

    @property
    def target_path(self) -> str:
        return self.old_path if self.is_deleted_file else self.new_path


@dataclass(frozen=True)
class PatchIssue:
    """Single alignment, syntax, or blast-radius issue discovered during verification."""

    severity: str
    code: str
    file_path: str
    message: str
    line: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "file_path": self.file_path,
            "message": self.message,
            "line": self.line,
        }


@dataclass(frozen=True)
class BlastRadiusMetrics:
    """Line and file churn metrics for a patch."""

    files_touched: int
    hunks_total: int
    lines_added: int
    lines_deleted: int
    total_churn: int
    net_delta: int

    def to_dict(self) -> Dict[str, int]:
        return {
            "files_touched": self.files_touched,
            "hunks_total": self.hunks_total,
            "lines_added": self.lines_added,
            "lines_deleted": self.lines_deleted,
            "total_churn": self.total_churn,
            "net_delta": self.net_delta,
        }


@dataclass(frozen=True)
class PatchVerificationReport:
    """Result of verifying and applying a unified diff."""

    is_valid: bool
    patched_files: Dict[str, str]
    issues: Tuple[PatchIssue, ...]
    blast_radius: BlastRadiusMetrics

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "patched_files": sorted(self.patched_files.keys()),
            "issues": [i.to_dict() for i in self.issues],
            "blast_radius": self.blast_radius.to_dict(),
        }


def _strip_diff_prefix(path_token: str) -> str:
    token = path_token.strip().split("\t")[0].strip()
    if token in ("/dev/null", "dev/null"):
        return "/dev/null"
    if token.startswith("a/") or token.startswith("b/"):
        return token[2:]
    return token


def parse_unified_diff(diff_text: str) -> List[FilePatch]:
    """Parse a standard unified diff string into FilePatch objects."""
    if not diff_text or not diff_text.strip():
        raise PatchVerificationError("EMPTY_DIFF", "Unified diff input is empty.")

    raw_lines = diff_text.splitlines()
    patches: List[FilePatch] = []
    i = 0
    n = len(raw_lines)

    while i < n:
        line = raw_lines[i]
        if line.startswith("--- "):
            if i + 1 >= n or not raw_lines[i + 1].startswith("+++ "):
                raise PatchVerificationError("MALFORMED_FILE_HEADER", f"Missing '+++' header after line {i + 1}.")
            old_path = _strip_diff_prefix(raw_lines[i][4:])
            new_path = _strip_diff_prefix(raw_lines[i + 1][4:])
            i += 2
            hunks: List[DiffHunk] = []
            while i < n and not raw_lines[i].startswith("--- "):
                cur = raw_lines[i]
                m = HUNK_HEADER_RE.match(cur)
                if m:
                    old_start = int(m.group(1))
                    old_count = int(m.group(2)) if m.group(2) is not None else 1
                    new_start = int(m.group(3))
                    new_count = int(m.group(4)) if m.group(4) is not None else 1
                    i += 1
                    hunk_lines: List[str] = []
                    old_seen = 0
                    new_seen = 0
                    while i < n:
                        hl = raw_lines[i]
                        if hl.startswith("--- ") or hl.startswith("@@ ") or hl.startswith("diff --git "):
                            break
                        if hl.startswith("\\ No newline at end of file"):
                            i += 1
                            continue
                        if hl == "" and old_seen >= old_count and new_seen >= new_count:
                            break
                        if not hl.startswith((" ", "+", "-")):
                            raise PatchVerificationError(
                                "INVALID_HUNK_LINE",
                                f"Unexpected hunk line prefix at diff line {i + 1}: {hl!r}",
                            )
                        if hl.startswith(" "):
                            old_seen += 1
                            new_seen += 1
                        elif hl.startswith("-"):
                            old_seen += 1
                        elif hl.startswith("+"):
                            new_seen += 1
                        hunk_lines.append(hl)
                        i += 1
                    hunks.append(
                        DiffHunk(
                            old_start=old_start,
                            old_count=old_count,
                            new_start=new_start,
                            new_count=new_count,
                            lines=tuple(hunk_lines),
                        )
                    )
                else:
                    i += 1
            patches.append(
                FilePatch(
                    old_path=old_path,
                    new_path=new_path,
                    hunks=tuple(hunks),
                    is_new_file=(old_path == "/dev/null"),
                    is_deleted_file=(new_path == "/dev/null"),
                )
            )
        else:
            i += 1

    if not patches:
        raise PatchVerificationError("NO_FILE_PATCHES", "No valid unified diff file headers found.")
    return patches


def _apply_hunks_to_lines(
    orig_lines: List[str],
    file_patch: FilePatch,
    max_fuzz_offset: int,
) -> Tuple[Optional[List[str]], List[PatchIssue]]:
    issues: List[PatchIssue] = []
    if file_patch.is_new_file:
        out: List[str] = []
        for hunk in file_patch.hunks:
            for hl in hunk.lines:
                if hl.startswith("+"):
                    out.append(hl[1:])
        return out, issues

    result = list(orig_lines)
    cumulative_offset = 0

    for idx, hunk in enumerate(file_patch.hunks, 1):
        expected_old = [hl[1:] for hl in hunk.lines if hl.startswith((" ", "-"))]
        replacement_new = [hl[1:] for hl in hunk.lines if hl.startswith((" ", "+"))]

        nominal_idx = max(0, (hunk.old_start - 1) + cumulative_offset)
        matched_idx: Optional[int] = None

        # Check exact position first, then bounded fuzz window
        candidate_offsets = [0]
        for d in range(1, max_fuzz_offset + 1):
            candidate_offsets.extend([d, -d])

        for delta in candidate_offsets:
            pos = nominal_idx + delta
            if pos < 0 or pos + len(expected_old) > len(result):
                continue
            if result[pos : pos + len(expected_old)] == expected_old:
                matched_idx = pos
                if delta != 0:
                    issues.append(
                        PatchIssue(
                            severity="warning",
                            code="HUNK_FUZZ_OFFSET",
                            file_path=file_patch.target_path,
                            message=f"Hunk #{idx} aligned with {delta:+d} line offset.",
                            line=pos + 1,
                        )
                    )
                break

        if matched_idx is None:
            issues.append(
                PatchIssue(
                    severity="error",
                    code="HUNK_CONTEXT_MISMATCH",
                    file_path=file_patch.target_path,
                    message=f"Hunk #{idx} context did not match near line {hunk.old_start}.",
                    line=hunk.old_start,
                )
            )
            return None, issues

        result[matched_idx : matched_idx + len(expected_old)] = replacement_new
        cumulative_offset += len(replacement_new) - len(expected_old)

    return result, issues


def verify_patch(
    diff_text: str,
    source_files: Dict[str, str],
    max_fuzz_offset: int = 3,
    max_files: Optional[int] = None,
    max_churn_lines: Optional[int] = None,
    check_python_ast: bool = True,
    strict: bool = False,
) -> PatchVerificationReport:
    """Apply unified diff in memory and verify hunk alignment, Python AST syntax, and blast radius."""
    patches = parse_unified_diff(diff_text)
    issues: List[PatchIssue] = []
    patched_files: Dict[str, str] = {}

    hunks_total = 0
    lines_added = 0
    lines_deleted = 0

    for fp in patches:
        hunks_total += len(fp.hunks)
        for h in fp.hunks:
            lines_added += sum(1 for l in h.lines if l.startswith("+"))
            lines_deleted += sum(1 for l in h.lines if l.startswith("-"))

        path = fp.target_path
        if fp.is_new_file:
            if path in source_files:
                issues.append(
                    PatchIssue("error", "NEW_FILE_EXISTS", path, f"Cannot create '{path}': file already exists.")
                )
                continue
            orig_lines: List[str] = []
        else:
            if fp.old_path not in source_files:
                issues.append(
                    PatchIssue("error", "TARGET_FILE_MISSING", fp.old_path, f"Target file '{fp.old_path}' not found.")
                )
                continue
            orig_lines = source_files[fp.old_path].splitlines()

        new_lines, align_issues = _apply_hunks_to_lines(orig_lines, fp, max_fuzz_offset=max_fuzz_offset)
        issues.extend(align_issues)
        if new_lines is None:
            continue

        if fp.is_deleted_file:
            continue

        new_text = "\n".join(new_lines) + ("\n" if new_lines else "")
        patched_files[path] = new_text

        if check_python_ast and path.endswith(".py"):
            try:
                ast.parse(new_text, filename=path)
            except SyntaxError as exc:
                issues.append(
                    PatchIssue(
                        severity="error",
                        code="PYTHON_AST_SYNTAX_ERROR",
                        file_path=path,
                        message=f"SyntaxError: {exc.msg}",
                        line=exc.lineno,
                    )
                )

    blast = BlastRadiusMetrics(
        files_touched=len(patches),
        hunks_total=hunks_total,
        lines_added=lines_added,
        lines_deleted=lines_deleted,
        total_churn=lines_added + lines_deleted,
        net_delta=lines_added - lines_deleted,
    )

    if max_files is not None and blast.files_touched > max_files:
        issues.append(
            PatchIssue(
                severity="error",
                code="BLAST_RADIUS_FILES_EXCEEDED",
                file_path="*",
                message=f"Patch touches {blast.files_touched} files, exceeding limit of {max_files}.",
            )
        )
    if max_churn_lines is not None and blast.total_churn > max_churn_lines:
        issues.append(
            PatchIssue(
                severity="error",
                code="BLAST_RADIUS_CHURN_EXCEEDED",
                file_path="*",
                message=f"Patch churn is {blast.total_churn} lines, exceeding limit of {max_churn_lines}.",
            )
        )

    has_errors = any(i.severity == "error" for i in issues)
    if strict and has_errors:
        first = next(i for i in issues if i.severity == "error")
        raise PatchVerificationError(first.code, f"{first.file_path}: {first.message}")

    return PatchVerificationReport(
        is_valid=not has_errors,
        patched_files=patched_files,
        issues=tuple(issues),
        blast_radius=blast,
    )


def verify_patch_in_tempdir(
    diff_text: str,
    repo_dir: str,
    max_fuzz_offset: int = 3,
    max_files: Optional[int] = None,
    max_churn_lines: Optional[int] = None,
) -> PatchVerificationReport:
    """Copy referenced repository files to an isolated temp workspace and verify the patch."""
    patches = parse_unified_diff(diff_text)
    root = Path(repo_dir)
    sources: Dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="patch_verify_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for fp in patches:
            if not fp.is_new_file:
                src = root / fp.old_path
                if src.is_file():
                    content = src.read_text(encoding="utf-8")
                    sources[fp.old_path] = content
                    dst = tmp_root / fp.old_path
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_text(content, encoding="utf-8")
        return verify_patch(
            diff_text=diff_text,
            source_files=sources,
            max_fuzz_offset=max_fuzz_offset,
            max_files=max_files,
            max_churn_lines=max_churn_lines,
        )
