"""cgdiff: draw how a change alters a repository's call graph."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import links, pullrequest, render, sources, walkthrough
from .extract import ExtractionError, excluder, extract, log, resolve, run, snapshot_dir
from .graphdiff import add_public_chains, changed_lines, diff, slice_view
from .languages import LANGUAGES, source_counts

BUNDLE_URL = "https://github.com/github/codeql-action/releases"


def repo_name(repo: Path) -> str:
    url = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                         text=True, capture_output=True).stdout.strip()
    name = url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return name or repo.resolve().name


def pr_arg(text: str) -> int | tuple[str, int]:
    if text.isdigit():
        return int(text)
    if parsed := pullrequest.parse_url(text):
        return parsed
    raise argparse.ArgumentTypeError(
        f"expected a pull request URL, such as https://github.com/temporalio/sdk-go/pull/2955, "
        f"or number; got {text!r}")


def parse_args(argv):
    p = argparse.ArgumentParser(prog="cgdiff", description=__doc__)
    p.add_argument("--lang", choices=sorted(LANGUAGES),
                   help="language to draw (default: the one most changed source files are in)")
    p.add_argument("--pr", type=pr_arg, metavar="URL",
                   help="pull request to diff, which sets --base and --head and fetches its "
                        "commits if needed; a number instead only points GitHub links at it")
    p.add_argument("--base",
                   help="base revision; for a pull request, the merge base with the target branch")
    p.add_argument("--head", help="head revision")
    p.add_argument("--repo", type=Path,
                   help="git repository (default: . or, with a --pr URL, wherever has the "
                        "commits, fetching them into the cache if nothing local does)")
    p.add_argument("--out", type=Path,
                   help="output directory (default: a directory under the system's temporary "
                        "directory, named after the repository and pull request or commits)")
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
    p.add_argument("--github-repo", metavar="OWNER/NAME",
                   help="GitHub repository for links (default: from the git remotes)")
    p.add_argument("--title",
                   help="title for the viewer's header (default: with --pr, the pull "
                        "request's title, fetched from GitHub; otherwise the head commit's subject)")
    a = p.parse_args(argv)
    if isinstance(a.pr, tuple):
        if a.base or a.head:
            p.error("--pr with a URL sets --base and --head; leave them out")
        if a.github_repo and a.github_repo != a.pr[0]:
            p.error(f"--github-repo {a.github_repo} disagrees with the --pr URL's {a.pr[0]}")
    elif not (a.base and a.head):
        p.error("--base and --head are required, unless --pr is a pull request URL")
    return a


def choose_language(repo: Path, base: str, head: str) -> str:
    """The language most of the change's source files are in."""
    paths = run(["git", "-C", repo, "diff", "--name-only", "-z", "--no-renames", base, head],
                quiet=True).split("\0")
    ranked = source_counts(p for p in paths if p).most_common()
    if not ranked:
        sys.exit(f"cgdiff: none of the changed files is source code that cgdiff draws; pass "
                 f"--lang to choose a language ({', '.join(sorted(LANGUAGES))})")
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        sys.exit(f"cgdiff: as many changed files are {ranked[0][0]} as {ranked[1][0]} "
                 f"({ranked[0][1]} each); pass --lang to choose")
    name, n = ranked[0]
    others = ", ".join(f"{k} ({v})" for k, v in ranked[1:])
    log(f"drawing {name}, the language of {n} changed files"
        + (f"; also changed: {others}, which --lang draws instead" if others else ""))
    return name


def main(argv=None) -> None:
    a = parse_args(argv)
    if not shutil.which(a.codeql):
        sys.exit(f"cgdiff: CodeQL CLI not found at {a.codeql!r}. Install the CodeQL bundle "
                 f"from {BUNDLE_URL}, then pass --codeql or set CODEQL.")

    pr, title, github = a.pr, a.title, a.github_repo
    try:
        if isinstance(pr, tuple):
            github, number = pr
            log(f"asking GitHub about {github}#{number}")
            found = pullrequest.lookup(github, number)
            a.repo = pullrequest.checkout(found, a.repo, a.cache, log)
            a.base, a.head, pr = found.base, found.head, number
            title = title or found.title
    except pullrequest.PullRequestError as e:
        sys.exit(f"cgdiff: {e}")
    a.repo = a.repo or Path(".")

    try:
        base_sha, head_sha = resolve(a.repo, a.base), resolve(a.repo, a.head)
        lang = LANGUAGES[a.lang or choose_language(a.repo, base_sha, head_sha)]
        excluded = excluder([*lang.exclude, *a.exclude])
        is_test = excluder(lang.tests)
        base = extract(a.codeql, lang, a.repo, base_sha, a.cache, excluded, is_test)
        head = extract(a.codeql, lang, a.repo, head_sha, a.cache, excluded, is_test)
    except ExtractionError as e:
        sys.exit(f"cgdiff: {e}")

    old_lines, new_lines = changed_lines(a.repo, base_sha, head_sha)
    d = diff(base, head, old_lines, new_lines)
    view = slice_view(base, head, d, a.context_callers)
    reached = add_public_chains(head, view)

    name = repo_name(a.repo)
    github = github or links.github_repo(a.repo)
    if pr and title is None and github:
        log(f"asking GitHub for the title of {github}#{pr}")
    meta = {**links.heading(a.repo, base_sha, head_sha, github, pr, title),
            "repo": name, "lang": lang.name, "base": base_sha, "head": head_sha,
            "stats": {**render.stats(d), "public_reached": len(reached)}}
    if pr and meta["title"] is None:
        log("  no title found; the header shows the number only (set one with --title)")
    code = sources.for_view(a.repo, base_sha, head_sha, base, head, view)
    meta["links"] = links.for_viewer(
        a.repo, base_sha, head_sha, snapshot_dir(a.cache, lang, base_sha),
        snapshot_dir(a.cache, lang, head_sha), github, pr)
    data = render.view_data(view, meta, code)

    out = a.out or Path(tempfile.gettempdir()) / "cgdiff" / (
        f"{name}-{pr}" if pr else f"{name}-{base_sha[:7]}-{head_sha[:7]}")
    out.mkdir(parents=True, exist_ok=True)
    previous = walkthrough.commits(out)
    (out / "diff.json").write_text(json.dumps(data, indent=1))
    (out / "viewer.html").write_text(render.viewer_html(data))
    walkthrough.prepare(out, previous, (base_sha, head_sha), log)

    s = meta["stats"]
    log(f"{s['added']} added, {s['removed']} removed, {s['modified']} modified functions "
        f"({s['signature_changes']} signature changes); {s['added_edges']} added and "
        f"{s['removed_edges']} removed calls; reachable from {len(reached)} public functions")
    log(f"open {out / 'viewer.html'}")
    log(f"for a walkthrough, point an agent at {out / 'AGENTS.md'}")


if __name__ == "__main__":
    main()
