"""Compare two call graphs and pick the part worth drawing."""
from __future__ import annotations

import re
import subprocess
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from .model import CallGraph, Edge, Function

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

Lines = dict[str, set[int]]


def parse_hunks(diff_text: str) -> tuple[Lines, Lines]:
    """Changed line numbers per path, for the old and the new side of a -U0 diff."""
    old, new = defaultdict(set), defaultdict(set)
    old_path = new_path = None
    in_header = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_header, old_path, new_path = True, None, None
        elif in_header and line.startswith("--- "):
            old_path = line[6:] if line.startswith("--- a/") else None
        elif in_header and line.startswith("+++ "):
            new_path = line[6:] if line.startswith("+++ b/") else None
        elif m := HUNK.match(line):
            in_header = False
            o_start, o_len, n_start, n_len = m.groups()
            o_len = 1 if o_len is None else int(o_len)
            n_len = 1 if n_len is None else int(n_len)
            if old_path:
                old[old_path].update(range(int(o_start), int(o_start) + o_len))
            if new_path:
                new[new_path].update(range(int(n_start), int(n_start) + n_len))
    return dict(old), dict(new)


def changed_lines(repo: Path, base: str, head: str, context: int = 0) -> tuple[Lines, Lines]:
    """Lines in the diff's hunks per side: the changed lines, plus `context`
    unchanged lines around them."""
    # Pin the output format against user config (noprefix, color, difftools).
    out = subprocess.run(
        ["git", "-C", str(repo), "diff", f"-U{context}", "--no-color", "--no-ext-diff",
         "--find-renames", "--src-prefix=a/", "--dst-prefix=b/", base, head],
        check=True, text=True, capture_output=True).stdout
    return parse_hunks(out)


@dataclass
class GraphDiff:
    added: set[str]
    removed: set[str]
    modified: set[str]
    # Base id -> head id for functions whose signature changed (Java overloads
    # carry parameter types in their ids).
    renamed: dict[str, str]
    added_edges: set[Edge]
    removed_edges: set[Edge]


def _touched(fn: Function, lines: Lines) -> bool:
    changed = lines.get(fn.file)
    return bool(changed) and any(fn.start <= n <= fn.end for n in changed)


def _name_key(fid: str) -> str:
    return fid.split("(", 1)[0]


def _pair_signature_changes(removed: set[str], added: set[str]) -> dict[str, str]:
    by_name_removed, by_name_added = defaultdict(list), defaultdict(list)
    for fid in removed:
        by_name_removed[_name_key(fid)].append(fid)
    for fid in added:
        by_name_added[_name_key(fid)].append(fid)
    # Only unambiguous pairs; several same-name overloads stay as removed + added.
    return {by_name_removed[k][0]: by_name_added[k][0]
            for k in by_name_removed.keys() & by_name_added.keys()
            if len(by_name_removed[k]) == 1 and len(by_name_added[k]) == 1}


def base_edges(base: CallGraph, renamed: dict[str, str]) -> dict[Edge, list[str]]:
    """Base edges with signature-changed functions under their head ids."""
    r = lambda fid: renamed.get(fid, fid)
    return {(r(c), r(e)): sites for (c, e), sites in base.edges.items()}


def diff(base: CallGraph, head: CallGraph, old_lines: Lines, new_lines: Lines) -> GraphDiff:
    removed = base.functions.keys() - head.functions.keys()
    added = head.functions.keys() - base.functions.keys()
    renamed = _pair_signature_changes(removed, added)
    removed -= renamed.keys()
    added -= set(renamed.values())

    modified = {fid for fid in base.functions.keys() & head.functions.keys()
                if _touched(head.functions[fid], new_lines)
                or _touched(base.functions[fid], old_lines)}
    modified |= set(renamed.values())

    before = base_edges(base, renamed).keys()
    after = head.edges.keys()
    return GraphDiff(added, removed, modified, renamed, after - before, before - after)


@dataclass
class ViewNode:
    id: str
    grp: str
    label: str
    status: str  # added | removed | modified | context
    in_repo: bool
    file: str | None = None
    start: int = 0
    previous_id: str | None = None  # set when the signature changed
    public: bool = False
    chain: bool = False  # only on a caller chain up to the public API
    test: bool = False


@dataclass
class ViewEdge:
    source: str
    target: str
    kind: str  # added | removed | context | dispatch (interface method to implementation)
    sites: list[str] = field(default_factory=list)
    chain: bool = False


@dataclass
class View:
    nodes: dict[str, ViewNode]
    edges: list[ViewEdge]


def slice_view(base: CallGraph, head: CallGraph, d: GraphDiff, context_callers: int = 3) -> View:
    """Changed functions and calls, plus a few unchanged callers of each added
    or modified function so a reader can see where it sits, and as many tests
    that call it."""
    previous = {new: old for old, new in d.renamed.items()}
    nodes: dict[str, ViewNode] = {}

    def add(fid: str, status: str) -> None:
        if fid in nodes:
            if nodes[fid].status == "context":
                nodes[fid].status = status
            return
        fn = head.get(fid) or base.get(fid) or Function(fid, "?", fid, in_repo=False)
        nodes[fid] = ViewNode(fid, fn.grp, fn.label, status, fn.in_repo, fn.file, fn.start,
                              previous.get(fid), fn.public, test=fn.test)

    for fid in sorted(d.added):
        add(fid, "added")
    for fid in sorted(d.removed):
        add(fid, "removed")
    for fid in sorted(d.modified):
        add(fid, "modified")

    edges: list[ViewEdge] = []
    seen: set[Edge] = set()

    def connect(c: str, e: str, kind: str, sites: list[str]) -> None:
        add(c, "context")
        add(e, "context")
        edges.append(ViewEdge(c, e, kind, sites))
        seen.add((c, e))

    before = base_edges(base, d.renamed)
    for c, e in sorted(d.added_edges):
        connect(c, e, "added", head.edges[(c, e)])
    for c, e in sorted(d.removed_edges):
        connect(c, e, "removed", before[(c, e)])

    callers = defaultdict(list)
    for c, e in head.edges:
        callers[e].append(c)
    is_test = lambda fid: (fn := head.get(fid)) is not None and fn.test
    focus = [fid for fid, n in nodes.items() if n.status in ("added", "modified")]
    for fid in focus:
        # Tests get their own share, so they do not crowd out real callers.
        for want_tests in (False, True):
            picked = [c for c in sorted(callers[fid]) if is_test(c) == want_tests]
            for c in picked[:context_callers]:
                if (c, fid) not in seen:
                    connect(c, fid, "context", head.edges[(c, fid)])

    # Unchanged calls between nodes already drawn keep the picture connected.
    for (c, e), sites in sorted(head.edges.items()):
        if c in nodes and e in nodes and (c, e) not in seen and nodes[e].in_repo:
            connect(c, e, "context", sites)
    return View(nodes, edges)


def add_public_chains(head: CallGraph, view: View) -> list[str]:
    """Trace callers of every added or modified function up to the public API.

    Walks callers breadth-first, from an interface method to its
    implementations as well, and stops at public functions. Each public
    function reached gets its shortest chain to a change, added to the view as
    `chain` nodes and edges. Returns the public functions reached, nearest
    first.
    """
    # Tests are not on the way to the public API.
    is_test = lambda fid: (fn := head.get(fid)) is not None and fn.test
    callers: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for c, e in head.edges:
        if not is_test(c):
            callers[e].append((c, "context"))
    for sup, impl in head.overrides:
        callers[impl].append((sup, "dispatch"))

    seeds = sorted(fid for fid, n in view.nodes.items()
                   if n.status in ("added", "modified") and not n.test)
    toward: dict[str, tuple[str, str] | None] = dict.fromkeys(seeds)
    queue, reached = deque(seeds), []
    while queue:
        fid = queue.popleft()
        if (fn := head.get(fid)) and fn.public:
            reached.append(fid)
            continue
        for c, kind in sorted(callers[fid]):
            if c not in toward:
                toward[c] = (fid, kind)
                queue.append(c)

    drawn = {(e.source, e.target) for e in view.edges}
    for fid in reached:
        while (step := toward[fid]) is not None:
            callee, kind = step
            for x in (fid, callee):
                if x not in view.nodes:
                    fn = head.get(x)
                    view.nodes[x] = ViewNode(x, fn.grp, fn.label, "context", fn.in_repo, fn.file,
                                             fn.start, public=fn.public, chain=True)
            if (fid, callee) not in drawn:
                drawn.add((fid, callee))
                view.edges.append(ViewEdge(fid, callee, kind, head.edges.get((fid, callee), []),
                                           chain=True))
            fid = callee
    return reached
