"""Snapshot a revision, build its CodeQL database and load its call graph."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .languages import BLANK_PREFIX, Language
from .model import CallGraph, Function

# `codeql database create` can exit 0 after an extractor crash, so extraction
# is checked against the files on disk instead.
MIN_COVERAGE = 0.9
RESULT_SETS = ("functions", "edges", "files", "public", "overrides")
OPTIONAL_RESULT_SETS = ("tests",)

Tables = dict[str, list[list[str]]]


class ExtractionError(Exception):
    pass


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def run(cmd: list, quiet: bool = False, env: Mapping[str, str] | None = None) -> str:
    cmd = [str(c) for c in cmd]
    start = time.monotonic()
    if not quiet:
        log("+ " + " ".join([*(f"{k}={shlex.quote(v)}" for k, v in (env or {}).items()), *cmd]))
    proc = subprocess.run(cmd, text=True, capture_output=True,
                          env={**os.environ, **env} if env else None)
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout).strip().splitlines()[-20:])
        raise ExtractionError(f"`{' '.join(cmd)}` exited with {proc.returncode}:\n{tail}")
    if not quiet:
        log(f"  ({time.monotonic() - start:.0f}s)")
    return proc.stdout


def resolve(repo: Path, rev: str) -> str:
    return run(["git", "-C", repo, "rev-parse", "--verify", f"{rev}^{{commit}}"], quiet=True).strip()


def excluder(patterns: Iterable[str]) -> Callable[[str], bool]:
    compiled = [re.compile(p) for p in patterns]
    return lambda path: any(p.search(path) for p in compiled)


def snapshot(repo: Path, sha: str, dest: Path, lang: Language) -> None:
    """Export `sha` to `dest` without touching the repo's worktrees."""
    if dest.exists():
        return
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    git = subprocess.Popen(["git", "-C", str(repo), "archive", sha], stdout=subprocess.PIPE)
    tar = subprocess.run(["tar", "-x", "-C", str(tmp)], stdin=git.stdout)
    git.stdout.close()
    if git.wait() != 0 or tar.returncode != 0:
        raise ExtractionError(f"could not export {sha} from {repo} with git archive")
    if lang.prepare:
        lang.prepare(tmp)
    tmp.rename(dest)


def build_database(codeql: str, lang: Language, src: Path, db: Path) -> None:
    args = list(lang.create_args)
    if lang.dependency_dir_option:
        # db is <cache>/<lang>/<sha>/db; dependencies go in <cache>/<lang>/deps.
        args.append(f"--extractor-option={lang.dependency_dir_option}={db.parent.parent / 'deps'}")
    # The marker records how the database was built, so changing the
    # arguments (or the cgdiff version that chose them) rebuilds it.
    done = db.with_name(db.name + ".complete")
    marker = "\n".join([*args, *(f"{k}={v}" for k, v in sorted(lang.env.items()))])
    if done.exists() and done.read_text() == marker:
        return
    run([codeql, "database", "create", db, f"--source-root={src}", "--overwrite",
         "--threads=0", *args], env=lang.env)
    done.write_text(marker)


def run_query(codeql: str, lang: Language, db: Path, bqrs: Path) -> Tables:
    if not (lang.query_dir / "codeql-pack.lock.yml").exists():
        run([codeql, "pack", "install", lang.query_dir])
    run([codeql, "query", "run", lang.query_dir / "callgraph.ql", f"--database={db}",
         f"--output={bqrs}", "--threads=0"])
    present = {rs["name"] for rs in json.loads(
        run([codeql, "bqrs", "info", "--format=json", bqrs], quiet=True))["result-sets"]}
    tables = {}
    for rs in RESULT_SETS + OPTIONAL_RESULT_SETS:
        if rs not in present and rs in OPTIONAL_RESULT_SETS:
            tables[rs] = []
            continue
        text = run([codeql, "bqrs", "decode", bqrs, f"--result-set={rs}", "--format=csv",
                    "--no-titles"], quiet=True)
        tables[rs] = list(csv.reader(io.StringIO(text)))
    return tables


def check_coverage(lang: Language, src: Path, extracted: set[str],
                   excluded: Callable[[str], bool]) -> float:
    expected = {str(p.relative_to(src)) for ext in lang.extensions for p in src.rglob("*" + ext)}
    expected = {f for f in expected if not excluded(f) and "/node_modules/" not in f"/{f}"}
    coverage = len(expected & extracted) / max(1, len(expected))
    if coverage < MIN_COVERAGE:
        missing = sorted(expected - extracted)
        raise ExtractionError(
            f"CodeQL extracted {coverage:.0%} of the {len(expected)} {'/'.join(lang.extensions)} files in "
            f"{src} (minimum {MIN_COVERAGE:.0%}), so the call graph would be incomplete. "
            f"Missing, for example: {', '.join(missing[:5])}. "
            f"Look for extractor errors in {src.parent / 'db' / 'log'}.")
    return coverage


def load(tables: Tables, excluded: Callable[[str], bool],
         is_test: Callable[[str], bool] = lambda path: False) -> CallGraph:
    g = CallGraph()
    named_tests = {row[0] for row in tables.get("tests", [])}
    for fid, grp, label, path, start, end in tables["functions"]:
        if not excluded(path) and not label.startswith(BLANK_PREFIX):
            g.functions[fid] = Function(fid, grp, label, path, int(start), int(end),
                                        test=is_test(path) or fid in named_tests)

    sites = defaultdict(set)
    callees = {}
    for caller, callee, grp, label, path, line in tables["edges"]:
        if caller not in g.functions or caller == callee:
            continue
        sites[(caller, callee)].add(f"{path}:{line}")
        if callee not in g.functions:
            callees[callee] = (grp, label)

    repo_groups = {f.grp for f in g.functions.values()}
    for impl, sup, grp, label in tables["overrides"]:
        if impl in g.functions and grp in repo_groups and impl != sup:
            g.overrides.add((sup, impl))
            if sup not in g.functions:
                callees.setdefault(sup, (grp, label))

    public = {row[0] for row in tables["public"]}
    g.functions = {fid: replace(f, public=fid in public and not f.test)
                   for fid, f in g.functions.items()}
    g.callees = {fid: Function(fid, grp, label, in_repo=grp in repo_groups,
                               public=grp in repo_groups and fid in public)
                 for fid, (grp, label) in callees.items()}
    g.edges = {e: sorted(s, key=_site_key) for e, s in sites.items()}
    return g


def _site_key(site: str):
    path, _, line = site.rpartition(":")
    return path, int(line)


def snapshot_dir(cache: Path, lang: Language, sha: str) -> Path:
    """Where `sha`'s source is exported; extract() keeps its database beside it."""
    return cache / lang.name / sha[:12] / "src"


def extract(codeql: str, lang: Language, repo: Path, sha: str, cache: Path,
            excluded: Callable[[str], bool],
            is_test: Callable[[str], bool] = lambda path: False) -> CallGraph:
    src = snapshot_dir(cache, lang, sha)
    root, db = src.parent, src.parent / "db"
    snapshot(repo, sha, src, lang)
    build_database(codeql, lang, src, db)
    tables = run_query(codeql, lang, db, root / "callgraph.bqrs")
    coverage = check_coverage(lang, src, {r[0] for r in tables["files"]}, excluded)
    g = load(tables, excluded, is_test)
    log(f"{sha[:12]}: {len(g.functions)} functions, {len(g.edges)} call edges, "
        f"{coverage:.0%} of files extracted")
    return g
