"""Function source and side-by-side diffs for the viewer's source cards."""
from __future__ import annotations

import difflib
import itertools
import re
import subprocess
from pathlib import Path

from .graphdiff import View
from .model import CallGraph, Function

# A row is [old index, new index, changed]: indexes into each side's lines.
# One side is None where the other has a line with no counterpart, so the two
# columns stay aligned. A changed pair of similar lines adds the [start, end)
# character ranges that differ on each side: [old, new, 1, old ranges, new ranges].
Row = list

# Identifiers and numbers, runs of spaces, and single punctuation marks.
TOKEN = re.compile(r"\w+|\s+|[^\w\s]")
# Word highlights help only when most of a line survived the change; otherwise
# they would light up nearly all of it.
MIN_SHARED = 0.5


class GitFiles:
    """Reads files at a revision with `git show`, once per (revision, path)."""

    def __init__(self, repo: Path):
        self.repo = repo
        self._cache: dict[tuple[str, str], list[str]] = {}

    def lines(self, sha: str, path: str) -> list[str]:
        key = (sha, path)
        if key not in self._cache:
            proc = subprocess.run(["git", "-C", str(self.repo), "show", f"{sha}:{path}"],
                                  capture_output=True)
            text = proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else ""
            self._cache[key] = text.split("\n")
        return self._cache[key]

    def function(self, sha: str, fn: Function) -> list[str]:
        return self.lines(sha, fn.file)[fn.start - 1:fn.end]


def _tidy(text: str, ranges: list[list[int]]) -> list[list[int]]:
    """Join ranges that only spaces separate, and trim spaces off their ends
    unless a range is nothing but spaces."""
    out: list[list[int]] = []
    for r in ranges:
        if out and text[out[-1][1]:r[0]].isspace():
            out[-1][1] = r[1]
        else:
            out.append(r)
    for r in out:
        part = text[r[0]:r[1]]
        if not part.isspace():
            r[0] += len(part) - len(part.lstrip())
            r[1] -= len(part) - len(part.rstrip())
    return out


def word_changes(old: str, new: str) -> tuple[list[list[int]], list[list[int]]] | None:
    """The character ranges that differ between two versions of a line, by
    token, or None when the lines share too little for that to help."""
    a, b = TOKEN.findall(old), TOKEN.findall(new)
    at = list(itertools.accumulate(map(len, a), initial=0))
    bt = list(itertools.accumulate(map(len, b), initial=0))
    old_ranges, new_ranges, shared = [], [], 0
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            # Indentation is shared by most lines, so it does not count.
            shared += sum(len(t) for t in a[i1:i2] if not t.isspace())
            continue
        if i2 > i1:
            old_ranges.append([at[i1], at[i2]])
        if j2 > j1:
            new_ranges.append([bt[j1], bt[j2]])
    content = max(len("".join(old.split())), len("".join(new.split())))
    if not content or shared / content < MIN_SHARED:
        return None
    return _tidy(old, old_ranges), _tidy(new, new_ranges)


def side_by_side(old: list[str], new: list[str]) -> list[Row]:
    rows = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            rows += [[i1 + k, j1 + k, 0] for k in range(i2 - i1)]
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            i = i1 + k if i1 + k < i2 else None
            j = j1 + k if j1 + k < j2 else None
            words = word_changes(old[i], new[j]) if i is not None and j is not None else None
            rows.append([i, j, 1, *words] if words else [i, j, 1])
    return rows


def for_view(repo: Path, base_sha: str, head_sha: str, base: CallGraph, head: CallGraph,
             view: View) -> dict[str, dict]:
    """Source for every drawn function that has a body. Each side is
    {"file", "start", "lines"}; changed functions also get side-by-side `rows`.
    Sides are whole so the viewer can highlight multi-line comments and strings."""
    files = GitFiles(repo)

    def side(sha: str, fn: Function | None) -> dict | None:
        return {"file": fn.file, "start": fn.start, "lines": files.function(sha, fn)} if fn else None

    code = {}
    for fid, n in view.nodes.items():
        old = base.functions.get(n.previous_id or fid) if n.status != "added" else None
        new = head.functions.get(fid) if n.status != "removed" else None
        if n.status == "context":
            if new:
                code[fid] = {"new": side(head_sha, new)}
            continue
        if not (old or new):
            continue
        o, h = side(base_sha, old), side(head_sha, new)
        code[fid] = {"old": o, "new": h,
                     "rows": side_by_side(o["lines"] if o else [], h["lines"] if h else [])}
    return code
