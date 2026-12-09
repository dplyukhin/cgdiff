"""Pull requests on GitHub: what they compare, and a copy of their commits."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

URL = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)(?:[/?#].*)?")


class PullRequestError(Exception):
    pass


@dataclass(frozen=True)
class PullRequest:
    repo: str  # owner/name
    number: int
    title: str | None
    # The merge base with the target branch, as in GitHub's diff, and the head.
    base: str
    head: str


def parse_url(text: str) -> tuple[str, int] | None:
    """("owner/name", number) from a pull request's URL, or None."""
    m = URL.fullmatch(text.strip())
    return (f"{m[1]}/{m[2]}", int(m[3])) if m else None


def api(path: str) -> dict:
    """GET a GitHub REST API path: through the gh CLI when it is signed in,
    which also reaches private repositories, otherwise without credentials
    (which GitHub allows 60 times an hour)."""
    if shutil.which("gh"):
        try:
            proc = subprocess.run(["gh", "api", path], text=True, capture_output=True, timeout=30)
            if proc.returncode == 0:
                return json.loads(proc.stdout)
        except (subprocess.TimeoutExpired, ValueError):
            pass
    request = urllib.request.Request(f"https://api.github.com/{path}",
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "cgdiff"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise PullRequestError(f"GitHub answered {e.code} {e.reason} for {path}") from None
    except (OSError, ValueError) as e:
        raise PullRequestError(f"could not read {path} from GitHub: {e}") from None


def lookup(repo: str, number: int) -> PullRequest:
    """The pull request's title and commits, in two requests."""
    pr = api(f"repos/{repo}/pulls/{number}")
    try:
        target, head = pr["base"]["sha"], pr["head"]["sha"]
        compared = api(f"repos/{repo}/compare/{target}...{head}?per_page=1")
        base = compared["merge_base_commit"]["sha"]
    except (KeyError, TypeError):
        raise PullRequestError(f"GitHub's answer for {repo}#{number} has no base or head commit") from None
    title = pr.get("title")
    return PullRequest(repo, number, title if isinstance(title, str) else None, base, head)


def _has_commits(repo: Path, shas: tuple[str, ...]) -> bool:
    return all(subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                              capture_output=True).returncode == 0 for sha in shas)


def checkout(pr: PullRequest, repo: Path | None, cache: Path, log) -> Path:
    """Where to read the pull request's commits: `repo` if given, else the
    current directory if it has them, else cgdiff's own copy in the cache,
    which holds only the commits it has fetched."""
    shas = (pr.base, pr.head)
    if repo is not None:
        if not _has_commits(repo, shas):
            raise PullRequestError(
                f"{repo} lacks commit {pr.base[:12]} or {pr.head[:12]} of {pr.repo}#{pr.number}; "
                f"fetch them (git -C {repo} fetch origin {pr.base} pull/{pr.number}/head) "
                f"or leave out --repo")
        return repo
    if _has_commits(Path("."), shas):
        return Path(".")

    owner, name = pr.repo.split("/")
    git_dir = cache / "repos" / owner / f"{name}.git"
    git = lambda *args: subprocess.run(["git", "-C", str(git_dir), *args], text=True,
                                       capture_output=True)
    if not (git_dir / "HEAD").exists():
        git_dir.mkdir(parents=True, exist_ok=True)
        git("init", "--bare", "--quiet")
        git("remote", "add", "origin", f"https://github.com/{pr.repo}.git")
    missing = [sha for sha in dict.fromkeys(shas) if not _has_commits(git_dir, (sha,))]
    if missing:
        log(f"fetching {len(missing)} commit(s) of {pr.repo} into {git_dir}")
        # Only the commits themselves: cgdiff compares their trees and never
        # walks history. The refs keep them from being garbage-collected.
        proc = git("fetch", "--quiet", "--no-tags", "--depth=1", "origin",
                   *[f"+{sha}:refs/cgdiff/{sha}" for sha in missing])
        if proc.returncode != 0:
            raise PullRequestError(f"could not fetch {', '.join(s[:12] for s in missing)} from "
                                   f"https://github.com/{pr.repo}: {proc.stderr.strip()}")
    return git_dir
