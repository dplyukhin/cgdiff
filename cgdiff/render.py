"""The viewer: its data, and the HTML page that embeds it."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from .graphdiff import GraphDiff, View

VIEWER_TEMPLATE = Path(__file__).parent / "viewer.html"
DATA_PLACEHOLDER = "__CGDIFF_DATA__"


def _erase_type_args(label: str) -> str:
    # Overloads cannot differ only in type arguments, so these are noise here.
    while (erased := re.sub(r"<[^<>]*>", "", label)) != label:
        label = erased
    return label


def short_labels(view: View) -> dict[str, str]:
    """Drop parameter lists unless two nodes in the same package would collide.
    A quoted title, as in a TypeScript test's `test("title")`, is kept."""
    short = {fid: re.sub(r"\(([^\"'].*)\)$", "(…)", n.label) for fid, n in view.nodes.items()}
    counts = defaultdict(int)
    for fid, n in view.nodes.items():
        counts[(n.grp, short[fid])] += 1
    return {fid: short[fid] if counts[(n.grp, short[fid])] == 1 else _erase_type_args(n.label)
            for fid, n in view.nodes.items()}


def stats(d: GraphDiff) -> dict[str, int]:
    # Counts include tests.
    return {"added": len(d.added), "removed": len(d.removed), "modified": len(d.modified),
            "signature_changes": len(d.renamed), "added_edges": len(d.added_edges),
            "removed_edges": len(d.removed_edges)}


def view_data(view: View, meta: dict, code: dict[str, dict] | None = None) -> dict:
    """What the viewer draws. `code` maps function ids to sources.for_view output."""
    labels = short_labels(view)
    code = code or {}
    return {
        "meta": meta,
        "nodes": [{**asdict(n), "short": labels[fid], "code": code.get(fid)}
                  for fid, n in sorted(view.nodes.items())],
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
