# cgdiff

Shows how a change alters a repository's call graph: which functions and calls
it adds, removes or changes, and where they sit. It uses CodeQL to build the
call graph at both revisions, so supporting another language means writing one
query.

Supported languages: Go and Java.

## Requirements

- Python 3.10 or later, and git.
- The CodeQL bundle (the CLI plus its standard libraries), from
  https://github.com/github/codeql-action/releases. The CodeQL CLI is free to
  use on open-source codebases.
- For Go, the Go toolchain the repository needs, because the database is built
  by tracing `go build ./...`. Java needs no build.

## Usage

```sh
python3 -m cgdiff --lang go --repo ../sdk-go \
  --base "$(git -C ../sdk-go merge-base origin/main HEAD)" --head HEAD \
  --codeql ~/codeql/codeql
```

For a pull request, use the merge base with the target branch as `--base`.
`--codeql` defaults to `$CODEQL`, then `codeql` on `PATH`. Run
`python3 -m cgdiff --help` for the remaining options.

Outputs go to `./cgdiff-out` (set with `--out`):

| File | Contents |
|---|---|
| `viewer.html` | Interactive graph: zoom and pan, hover for details and call sites, filter by status, hide external calls, search. Loads its libraries from cdn.jsdelivr.net. |
| `graph.mmd` | The same graph as Mermaid, for a PR comment inside a `mermaid` code block. |
| `summary.md` | Added, removed, modified and re-signatured functions, and added and removed calls. |
| `diff.json` | The data the viewer draws. |

Snapshots and CodeQL databases are cached per commit in `~/.cache/cgdiff` (set
with `--cache` or `$CGDIFF_CACHE`), so a later diff against the same base reuses
its database. Building one takes about 20 seconds for the Go SDK and 3 minutes
for the Java SDK.

## How it works

1. **Snapshot.** `git archive` each revision into the cache, leaving the
   repository's worktrees alone.
2. **Extract.** `codeql database create` for each snapshot.
3. **Query.** `cgdiff/queries/<lang>/callgraph.ql` emits three tables:
   - `functions(id, grp, label, file, startLine, endLine)`: source functions
   - `edges(callerId, calleeId, calleeGrp, calleeLabel, file, line)`: call sites
   - `files(path)`: extracted files

   This is the only language-specific step.
4. **Check.** `codeql database create` can succeed after the extractor has
   crashed partway, so extracted files are compared with the files on disk and
   the run stops below 90% coverage.
5. **Diff.** Functions are identified by qualified name, never by line, so
   unrelated edits do not show up. A function whose body overlaps a changed
   line in `git diff` is marked modified. A removed and an added overload with
   the same name are paired as one signature change.
6. **Slice and render.** Draw the changed functions and calls, plus up to three
   unchanged callers of each added or modified function, grouped by package.

## Adding a language

Write `cgdiff/queries/<lang>/callgraph.ql` (and a `qlpack.yml` depending on
`codeql/<lang>-all`) that emits the three result sets above, then add a
`Language` entry in `cgdiff/languages.py` with the `database create` arguments
and the paths to exclude. Keep ids stable across edits: attribute calls made
inside closures and lambdas to the named function that contains them, because
anonymous functions get synthetic names that shift.

## Limitations

- Calls resolve to their static target. A call through an interface points at
  the interface method, not its implementations.
- Function values that are passed around but not called are edges in Go and
  Java (`h.handle`, `this::handle`), but a Go struct literal such as
  `&Err{}` is not a call, while Java's `new Err()` is.
- Java databases are built without compiling, so generated sources (such as
  the API protos) are missing and calls into them do not resolve.
- Test code, mocks and nested modules are excluded by default (see
  `cgdiff/languages.py`; add more with `--exclude`).
- CodeQL 2.27's Go extractor crashes on generic blank functions
  (`func _[T any]()`), so those are renamed in the snapshot before extraction.

## Development

```sh
python3 -m unittest
```
