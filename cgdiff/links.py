"""Where the viewer's links point: GitHub, and files for the Zed editor."""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from .graphdiff import changed_lines
from .pullrequest import PullRequestError, api

GITHUB_URL = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/*$")
# GitHub shows this many unchanged lines around each change in a pull request.
GITHUB_CONTEXT = 3


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], text=True,
                          capture_output=True).stdout


def github_repo(repo: Path, follow_local: bool = True) -> str | None:
    """"owner/name" from the repository's remotes, preferring origin. A remote
    that is a local path (as in a worktree of another checkout) is followed
    once."""
    remotes = {}
    for line in _git(repo, "remote", "-v").splitlines():
        name, url, *_ = line.split()
        remotes[name] = url
    for name in sorted(remotes, key=lambda n: (n != "origin", n)):
        if m := GITHUB_URL.search(remotes[name]):
            return f"{m[1]}/{m[2]}"
    if follow_local:
        for url in remotes.values():
            if Path(url).is_dir() and (found := github_repo(Path(url), follow_local=False)):
                return found
    return None


def pr_title(github: str, pr: int) -> str | None:
    try:
        title = api(f"repos/{github}/pulls/{pr}").get("title")
    except PullRequestError:
        return None
    return title if isinstance(title, str) else None


def heading(repo: Path, base_sha: str, head_sha: str, github: str | None, pr: int | None,
            title: str | None) -> dict:
    """What the viewer's header names: the pull request, or else the head
    commit, linked to GitHub when the repository is known."""
    if pr:
        if title is None and github:
            title = pr_title(github, pr)
        return {"title": title, "pr": pr,
                "url": f"https://github.com/{github}/pull/{pr}" if github else None}
    if title is None:
        title = _git(repo, "log", "-1", "--format=%s", head_sha).strip() or head_sha[:12]
    return {"title": title, "pr": None,
            "url": f"https://github.com/{github}/compare/{base_sha}...{head_sha}" if github else None}


def diff_anchors(repo: Path, base: str, head: str) -> dict[str, str]:
    """GitHub's pull request anchor for every path the diff touches, on either
    side. The anchor is the SHA-256 of the file's path, shared by its left (L)
    and right (R) lines; a renamed file is anchored by its new path."""
    anchor = lambda path: hashlib.sha256(path.encode()).hexdigest()
    out = _git(repo, "diff", "--name-status", "--find-renames", "-z", base, head).split("\0")
    anchors, i = {}, 0
    while i < len(out) and out[i]:
        status = out[i]
        if status[0] in "RC":
            old, new = out[i + 1], out[i + 2]
            anchors[new] = anchor(new)
            if status[0] == "R":
                anchors[old] = anchors[new]
            i += 3
        else:
            anchors[out[i + 1]] = anchor(out[i + 1])
            i += 2
    return anchors


def _ranges(lines: set[int]) -> list[list[int]]:
    ranges: list[list[int]] = []
    for n in sorted(lines):
        if ranges and n == ranges[-1][1] + 1:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    return ranges


def for_viewer(repo: Path, base_sha: str, head_sha: str, base_src: Path, head_src: Path,
               github: str | None, pr: int | None) -> dict:
    """Roots for Zed links on each side, and what GitHub links need.

    Base lines open the base snapshot in the cache. Head lines open the
    repository itself when it has the head commit checked out, so edits land
    in the working tree, and otherwise the head snapshot.
    """
    checked_out = _git(repo, "rev-parse", "HEAD").strip() == head_sha
    links = {"zed": {"old": str(base_src.resolve()),
                     "new": str((repo if checked_out else head_src).resolve())},
             "github": None}
    if github:
        gh = {"repo": github, "base": base_sha, "head": head_sha, "pr": pr}
        if pr:
            # Lines outside the diff's hunks have no anchor in the pull request,
            # so the viewer links those to the commit instead.
            old, new = changed_lines(repo, base_sha, head_sha, context=GITHUB_CONTEXT)
            gh["anchors"] = diff_anchors(repo, base_sha, head_sha)
            gh["shown"] = {"old": {p: _ranges(s) for p, s in old.items()},
                           "new": {p: _ranges(s) for p, s in new.items()}}
        links["github"] = gh
    return links
