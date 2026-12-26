"""Unified git diff parser mapping changed hunks to AST symbols and blast-radius callers."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffFile:
    file_path: str
    added_lines: list[tuple[int, str]] = field(default_factory=list)
    removed_lines: list[tuple[int, str]] = field(default_factory=list)
    changed_ranges: list[tuple[int, int]] = field(default_factory=list)
    hunks: list[str] = field(default_factory=list)


def parse_unified_diff(diff_text: str) -> list[DiffFile]:
    """Parse standard unified git diff text into structured per-file changes."""
    if not diff_text.strip():
        return []

    files: list[DiffFile] = []
    cur_file: DiffFile | None = None
    old_line = 0
    new_line = 0
    cur_hunk_lines: list[str] = []
    hunk_start_new = 0
    hunk_touched = False

    def _flush_hunk() -> None:
        nonlocal cur_hunk_lines, hunk_touched
        if cur_file and cur_hunk_lines:
            cur_file.hunks.append("\n".join(cur_hunk_lines))
            if hunk_touched:
                end_ln = max(hunk_start_new, new_line - 1)
                cur_file.changed_ranges.append((hunk_start_new, end_ln))
        cur_hunk_lines = []
        hunk_touched = False

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            _flush_hunk()
            if cur_file:
                files.append(cur_file)
                cur_file = None
            parts = line.split()
            if len(parts) >= 4:
                path = parts[3].removeprefix("b/")
                cur_file = DiffFile(file_path=path)
            continue

        if line.startswith("+++ "):
            target = line[4:].strip()
            if target != "/dev/null":
                path = target.removeprefix("b/").strip()
                if cur_file is None:
                    cur_file = DiffFile(file_path=path)
                else:
                    cur_file.file_path = path
            continue

        if line.startswith("--- ") or line.startswith("index ") or line.startswith("new file") or line.startswith("deleted file"):
            continue

        m = HUNK_RE.match(line)
        if m and cur_file is not None:
            _flush_hunk()
            old_line = int(m.group(1))
            new_line = int(m.group(3))
            hunk_start_new = new_line
            cur_hunk_lines = [line]
            continue

        if cur_file is None:
            continue

        if line.startswith("+"):
            cur_file.added_lines.append((new_line, line[1:]))
            cur_hunk_lines.append(line)
            new_line += 1
            hunk_touched = True
        elif line.startswith("-"):
            cur_file.removed_lines.append((old_line, line[1:]))
            cur_hunk_lines.append(line)
            old_line += 1
            hunk_touched = True
        elif line.startswith(" "):
            cur_hunk_lines.append(line)
            old_line += 1
            new_line += 1

    _flush_hunk()
    if cur_file:
        files.append(cur_file)
    return files
