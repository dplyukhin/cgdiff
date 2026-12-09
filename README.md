# cgdiff

cgdiff uses CodeQL to draw how a change alters a repository's call graph: the
functions and calls it adds, removes or modifies, their callers, and the public
API that reaches them, as an interactive page.

![cgdiff's viewer: a pull request's call graph, with one function's diff open](docs/screenshot.png)

## Requirements

- Python 3.10 or later, and git.
- The CodeQL bundle (the CLI and its libraries), from
  https://github.com/github/codeql-action/releases. The CLI is free to use on
  open-source code.
- Whatever the language needs:

| Language | `--lang` | Also needs |
|---|---|---|
| Go | `go` | The Go toolchain the repository needs |
| Java | `java` | Nothing |
| Python | `python` | Nothing |
| TypeScript, JavaScript | `typescript` | Node.js on `PATH`, which runs the extractor's TypeScript compiler |
| C# | `csharp` | The .NET SDK, to restore NuGet packages. The extractor downloads one if none is installed. |
| Ruby | `ruby` | Nothing |
| Rust | `rust` | A Rust toolchain, whose Cargo loads the workspace. rustup may install the toolchain the repository pins. |

No language needs the repository to be built.

## Usage

```sh
python3 -m cgdiff --lang go --pr https://github.com/temporalio/sdk-go/pull/2955
```

cgdiff prints where it wrote `viewer.html`; open it in a browser. Click a
function to see its diff. The `?` at the top right lists the shortcuts that
aren't obvious: type anywhere to search, hold Shift to hide added calls, and so
on.

To have an agent explain the change, point it at the output directory and ask
for a walkthrough. The directory's `AGENTS.md` tells it how: it fills in
`walkthrough.js` with pages of Markdown, each naming the functions to center
the graph on. Reload the viewer, and a map icon in the activity bar opens the
pages, with Prev and Next buttons.

- `--pr URL` compares the pull request's head with its merge base, as
  GitHub's diff does. It reads the commits from `--repo`, or the current
  directory, or else fetches just those two commits into the cache. Line links
  open in the pull request's diff on GitHub.
- Without a pull request, name the commits: `--repo PATH --base REV --head
  REV`. Adding `--pr NUMBER` still points line links at that pull request.
- `--codeql` defaults to `$CODEQL`, then `codeql` on `PATH`.
- Snapshots and databases are cached per commit in `~/.cache/cgdiff` (set with
  `--cache` or `$CGDIFF_CACHE`), so a later diff against the same base reuses
  them. Building one database for a Temporal SDK takes from 5 seconds
  (TypeScript) to about two minutes (Rust).
- Output goes to a directory under the system's temporary directory, named
  after the repository and pull request (set it with `--out`): `viewer.html`,
  `diff.json` (the data it draws), and `AGENTS.md` and `walkthrough.js` for a
  walkthrough. A walkthrough is kept when cgdiff runs again for the same
  commits. `viewer.html` embeds the absolute paths of the cache and the
  checkout, for links that open lines in Zed, so check it before sharing.
- Run cgdiff's own tests with `python3 -m unittest`.

## How it works

1. **Snapshot** each revision into the cache with `git archive`, leaving the
   repository's worktrees alone.
2. **Extract** each snapshot with `codeql database create`, test code
   included. The run stops if under 90% of source files were extracted, since
   an extractor can crash partway and still report success.
3. **Query** with `cgdiff/queries/<lang>/callgraph.ql`, the only
   language-specific step. It emits functions, calls, extracted files, public
   functions, overrides, and optionally which functions are tests. A new
   language needs this query and an entry in `cgdiff/languages.py`.
4. **Diff.** Functions are matched by qualified name, never by line. A
   function whose body overlaps a changed line is modified. A removed and an
   added overload with the same name are paired as a signature change.
5. **Draw** the changes, with up to three unchanged callers each
   (`--context-callers`), grouped by package. Each function's source is
   embedded from both revisions. Tests are hidden until asked for, and an
   unchanged function is hidden whenever the view leaves it connected to no
   change.
6. **Trace to the public API.** cgdiff walks callers back from each change,
   following an interface method to its implementations. It stops at public
   functions and skips tests. Each public function it reaches keeps its
   shortest chain, which the viewer shows on request.

What counts as public:

| Language | Public |
|---|---|
| Go | Exported functions and methods of exported types, in packages outside `internal/`, and what those packages re-export (`type Client = internal.Client`) |
| Java | Public members of public types outside `*.internal.*` packages |
| Python | Names without a leading underscore, in modules without one, and what a module re-exports by import or `__all__` |
| TypeScript | What a package's `main` or `exports` entry exports, without `private` or `@internal` members |
| C# | Public members of public types outside `Internal` namespaces |
| Ruby | Public methods and `initialize`, outside `Internal` namespaces and YARD `@api private` |
| Rust | `pub` items that other crates can reach from a library crate's root, directly or through `pub use`, `pub` methods of those types, and trait implementations for them |

## Network use

cgdiff reads revisions from the local repository and never fetches them.
Python, TypeScript and Ruby extraction use no network, and CodeQL's libraries
ship in the bundle.

| What | When | How much |
|---|---|---|
| Java dependencies (Maven Central) | The first Java database on a machine | About 430 jars (830 MB) for sdk-java, which CodeQL guesses from imports. They are kept in `<cache>/java/deps`, so later databases download only new ones. |
| C# packages (nuget.org) | Each C# database | About 1.5 GB for sdk-dotnet the first time, kept in `<cache>/csharp/deps`. Later builds check nuget.org and download only new packages. |
| Rust crates (crates.io) | Only for crates missing from Cargo's cache | The workspace's dependencies, into `~/.cargo/registry`, as `cargo fetch` would. Nothing on a machine that has built the repository. |
| Go modules (module proxy) | Only for modules missing from the module cache | Nothing on a machine that has built the repository. Go may also download a newer toolchain if `go.mod` asks for one. |
| Pull request (GitHub API) | Each run with `--pr` | With a URL, two requests for the title and commits; with a number, one for the title unless `--title` is set. They go through the `gh` CLI if it is signed in, otherwise to the REST API without credentials. |
| Pull request commits (GitHub) | A `--pr` URL whose commits aren't local or cached | The two commits, without history, into `<cache>/repos` |
| Viewer scripts (cdn.jsdelivr.net) | Each time `viewer.html` is opened | Cytoscape, ELK and highlight.js at pinned versions, about 510 KB compressed, cached by the browser. With a walkthrough, also marked and DOMPurify, about 17 KB, to render its Markdown. |

## Limitations

- Calls resolve to their static target. A call through an interface (or a
  Rust trait object or generic bound) points at the interface method. Only the
  public-API chains follow implementations, and only those of interfaces
  declared in the repository.
- Calls the extractor can't resolve are missing, not wrong. This happens most
  in dynamic code:
  - Python calls on untyped values
  - about 80% of Ruby call sites, though most calls on `self` resolve
  - TypeScript calls on `any` or loosely inferred receivers, and structural
    matches between types
  - delegates, reflection and `dynamic` in C#
- Chains stop at the first public function, and each shows one shortest path.
- Some distinct functions share an id and are drawn as one: TypeScript static
  and instance methods with the same name, and C# types with the same name. A
  C# partial method shows one file's lines.
- Code that runs when a TypeScript module loads has no caller.
- C# code declared in a library's namespace, as some extension methods are,
  makes that library's functions look like part of the repository.
- Java and C# databases are built without compiling, so generated sources
  (such as the API protos) are missing or excluded, and calls into them do not
  resolve.
- Rust databases are built without running build scripts or proc macros,
  since either would run the repository's code. What they generate is
  missing: protobuf bindings, derives such as serde's, and attribute macros'
  rewrites. Calls that a macro from another crate expands to (`info!`,
  `select!`) are left out, but calls in its arguments are kept.
- Generated code, tooling and nested modules are excluded per language (see
  `cgdiff/languages.py`; add more with `--exclude`).
- GitHub's pull request page has anchors only for the lines its diff shows, so
  links to other lines open the file at the commit.
- CodeQL 2.27's Go extractor crashes on generic blank functions
  (`func _[T any]()`), so cgdiff renames them in the snapshot first.
