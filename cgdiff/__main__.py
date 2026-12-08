"""cgdiff: draw how a change alters a repository's call graph."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import render
from .extract import ExtractionError, excluder, extract, log, resolve
from .graphdiff import changed_lines, diff, slice_view
from .languages import LANGUAGES

BUNDLE_URL = "https://github.com/github/codeql-action/releases"


def repo_name(repo: Path) -> str:
    url = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                         text=True, capture_output=True).stdout.strip()
    name = url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return name or repo.resolve().name


def parse_args(argv):
    p = argparse.ArgumentParser(prog="cgdiff", description=__doc__)
    p.add_argument("--lang", required=True, choices=sorted(LANGUAGES))
    p.add_argument("--base", required=True,
                   help="base revision; for a pull request, the merge base with the target branch")
    p.add_argument("--head", required=True, help="head revision")
    p.add_argument("--repo", type=Path, default=Path("."), help="git repository (default: .)")
    p.add_argument("--out", type=Path, default=Path("cgdiff-out"),
                   help="output directory (default: ./cgdiff-out)")
    p.add_argument("--cache", type=Path,
                   default=Path(os.environ.get("CGDIFF_CACHE", "~/.cache/cgdiff")).expanduser(),
                   help="where snapshots and CodeQL databases are kept, by commit "
                        "(default: $CGDIFF_CACHE or ~/.cache/cgdiff)")
    p.add_argument("--codeql", default=os.environ.get("CODEQL", "codeql"),
                   help="CodeQL CLI from the CodeQL bundle (default: $CODEQL or codeql on PATH)")
    p.add_argument("--exclude", action="append", default=[], metavar="REGEX",
                   help="also ignore files whose repo-relative path matches; repeatable")
    p.add_argument("--context-callers", type=int, default=3, metavar="N",
                   help="unchanged callers to show per added or modified function (default: 3)")
    return p.parse_args(argv)


def main(argv=None) -> None:
    a = parse_args(argv)
    if not shutil.which(a.codeql):
        sys.exit(f"cgdiff: CodeQL CLI not found at {a.codeql!r}. Install the CodeQL bundle "
                 f"from {BUNDLE_URL}, then pass --codeql or set CODEQL.")
    lang = LANGUAGES[a.lang]
    excluded = excluder([*lang.exclude, *a.exclude])

    try:
        base_sha, head_sha = resolve(a.repo, a.base), resolve(a.repo, a.head)
        base = extract(a.codeql, lang, a.repo, base_sha, a.cache, excluded)
        head = extract(a.codeql, lang, a.repo, head_sha, a.cache, excluded)
    except ExtractionError as e:
        sys.exit(f"cgdiff: {e}")

    old_lines, new_lines = changed_lines(a.repo, base_sha, head_sha)
    d = diff(base, head, old_lines, new_lines)
    view = slice_view(base, head, d, a.context_callers)

    name = repo_name(a.repo)
    meta = {"title": f"{name} {base_sha[:8]}..{head_sha[:8]}", "repo": name, "lang": lang.name,
            "base": base_sha, "head": head_sha, "stats": render.stats(d)}
    data = render.view_data(view, meta)

    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "summary.md").write_text(render.summary(base, head, d))
    (a.out / "graph.mmd").write_text(render.mermaid(view))
    (a.out / "diff.json").write_text(json.dumps(data, indent=1))
    (a.out / "viewer.html").write_text(render.viewer_html(data))

    s = meta["stats"]
    log(f"{s['added']} added, {s['removed']} removed, {s['modified']} modified functions "
        f"({s['signature_changes']} signature changes); {s['added_edges']} added and "
        f"{s['removed_edges']} removed calls")
    log(f"open {a.out / 'viewer.html'}")


if __name__ == "__main__":
    main()
