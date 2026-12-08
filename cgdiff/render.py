"""Outputs: Mermaid for PR comments, a Markdown summary, and the HTML viewer."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from .graphdiff import GraphDiff, View
from .model import CallGraph

VIEWER_TEMPLATE = Path(__file__).parent / "viewer.html"
DATA_PLACEHOLDER = "__CGDIFF_DATA__"

STATUS_CLASSES = [
    "  classDef added fill:#d3f9d8,stroke:#2b8a3e,color:#111",
    "  classDef removed fill:#ffe3e3,stroke:#c92a2a,color:#111,stroke-dasharray:4 3",
    "  classDef modified fill:#fff3bf,stroke:#e67700,color:#111",
    "  classDef context fill:#f1f3f5,stroke:#adb5bd,color:#495057",
]
EDGE_COLORS = {"added": "#2b8a3e", "removed": "#c92a2a"}
ARROWS = {"added": "==>", "removed": "-.->", "context": "-->"}


def _erase_type_args(label: str) -> str:
    # Overloads cannot differ only in type arguments, so these are noise here.
    while (erased := re.sub(r"<[^<>]*>", "", label)) != label:
        label = erased
    return label


def short_labels(view: View) -> dict[str, str]:
    """Drop parameter lists unless two nodes in the same package would collide."""
    short = {fid: re.sub(r"\((.+)\)$", "(…)", n.label) for fid, n in view.nodes.items()}
    counts = defaultdict(int)
    for fid, n in view.nodes.items():
        counts[(n.grp, short[fid])] += 1
    return {fid: short[fid] if counts[(n.grp, short[fid])] == 1 else _erase_type_args(n.label)
            for fid, n in view.nodes.items()}


def group_label(grp: str, in_repo: bool) -> str:
    return grp if in_repo else f"{grp} (external)"


def mermaid(view: View) -> str:
    labels = short_labels(view)
    ids = {fid: f"n{i}" for i, fid in enumerate(sorted(view.nodes))}
    # Mermaid treats <...> in labels as HTML.
    quote = lambda s: s.replace('"', "'").replace("<", "#lt;").replace(">", "#gt;")

    groups = defaultdict(list)
    for fid, n in view.nodes.items():
        groups[(not n.in_repo, n.grp)].append(fid)

    out = ["flowchart LR"]
    for i, ((external, grp), fids) in enumerate(sorted(groups.items())):
        out.append(f'  subgraph g{i}["{quote(group_label(grp, not external))}"]')
        for fid in sorted(fids):
            n = view.nodes[fid]
            label = labels[fid] + (" [signature]" if n.previous_id else "")
            out.append(f'    {ids[fid]}["{quote(label)}"]:::{n.status}')
        out.append("  end")

    edges = sorted(view.edges, key=lambda e: (e.kind, e.source, e.target))
    for e in edges:
        out.append(f"  {ids[e.source]} {ARROWS[e.kind]} {ids[e.target]}")
    out += STATUS_CLASSES
    for kind, color in EDGE_COLORS.items():
        idx = [str(i) for i, e in enumerate(edges) if e.kind == kind]
        if idx:
            out.append(f"  linkStyle {','.join(idx)} stroke:{color},stroke-width:2px")
    return "\n".join(out) + "\n"


def summary(base: CallGraph, head: CallGraph, d: GraphDiff) -> str:
    def label(fid: str) -> str:
        fn = head.get(fid) or base.get(fid)
        return fn.label if fn else fid

    sections = [
        ("Added functions", sorted(d.added)),
        ("Removed functions", sorted(d.removed)),
        ("Signature changes", [f"{a} -> {b}" for a, b in sorted(d.renamed.items())]),
        ("Modified functions", sorted(d.modified)),
        ("Added calls", [f"{label(c)} -> {label(e)}" for c, e in sorted(d.added_edges)]),
        ("Removed calls", [f"{label(c)} -> {label(e)}" for c, e in sorted(d.removed_edges)]),
    ]
    lines = []
    for title, items in sections:
        lines += [f"## {title} ({len(items)})", *[f"- {x}" for x in items], ""]
    return "\n".join(lines)


def stats(d: GraphDiff) -> dict[str, int]:
    return {"added": len(d.added), "removed": len(d.removed), "modified": len(d.modified),
            "signature_changes": len(d.renamed), "added_edges": len(d.added_edges),
            "removed_edges": len(d.removed_edges)}


def view_data(view: View, meta: dict) -> dict:
    labels = short_labels(view)
    return {
        "meta": meta,
        "nodes": [{**asdict(n), "short": labels[fid]} for fid, n in sorted(view.nodes.items())],
        "edges": [asdict(e) for e in view.edges],
    }


def viewer_html(data: dict) -> str:
    # Escaping <, > and & keeps labels such as `List<String>` or a stray
    # `</script>` from ending the script block; JSON parses them back.
    payload = (json.dumps(data, separators=(",", ":"))
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    template = VIEWER_TEMPLATE.read_text()
    if DATA_PLACEHOLDER not in template:
        raise RuntimeError(f"{VIEWER_TEMPLATE} has no {DATA_PLACEHOLDER} placeholder")
    return template.replace(DATA_PLACEHOLDER, payload)
