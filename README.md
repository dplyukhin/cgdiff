# cgdiff

cgdiff is a skill for Claude Code and Codex that explains a pull request
beside its call graph. It uses CodeQL to draw the functions and calls the
change adds, removes or modifies, their callers, and the public API that
reaches them, as an interactive page. Then the agent writes a walkthrough,
which the page shows a step at a time, centering the graph on what each step
is about and opening the lines of code it links to.

![cgdiff's viewer: a pull request's call graph, with one function's diff open](docs/screenshot.png)

## Install

You need:

- Python 3.10 or later, and git. If `python3` is older, set `CGDIFF_PYTHON`
  to a newer one.
- The CodeQL bundle (the CLI and its libraries), from
  https://github.com/github/codeql-action/releases, with its `codeql` on
  `PATH` or named by `CODEQL` in your shell's profile. The CLI is free to use
  on open-source code.
- Whatever the pull request's language needs:

| Language | Also needs |
|---|---|
| Go | The Go toolchain the repository needs |
| Java | Nothing |
| Python | Nothing |
| TypeScript, JavaScript | Node.js on `PATH`, which runs the extractor's TypeScript compiler |
| C# | The .NET SDK, to restore NuGet packages. The extractor downloads one if none is installed. |
| Ruby | Nothing |
| Rust | A Rust toolchain, whose Cargo loads the workspace. rustup may install the toolchain the repository pins. |

No language needs the repository to be built.

Then install the plugin. In Claude Code (2.1.275 or later):

```
/plugin install cgdiff --marketplace dplyukhin/cgdiff
```

In earlier versions, run `/plugin marketplace add dplyukhin/cgdiff`, then
`/plugin install cgdiff@cgdiff`. In Codex:

```sh
codex plugin marketplace add dplyukhin/cgdiff
codex plugin add cgdiff@cgdiff
```

Start a new session to load it. To update it, run `claude plugin update
cgdiff@cgdiff` or turn on auto-update for the marketplace in `/plugin`; in
Codex, run `codex plugin marketplace upgrade cgdiff`.

## Use

In Claude Code, run the skill with a pull request's URL:

```
/cgdiff:walkthrough https://github.com/temporalio/sdk-go/pull/2955
```

In Codex, pick `cgdiff:walkthrough` from `/skills`. In either, you can also
just ask for a walkthrough of a pull request, or for its call graph alone.

The agent runs cgdiff, writes the walkthrough and opens the page in your
browser. Most of cgdiff's time goes to building a CodeQL database of each
side, which for a Temporal SDK takes from 5 seconds (TypeScript) to about two
minutes (Rust). Later runs reuse the databases of commits they have seen. Run
it from a clone of the repository to skip fetching the commits.

In the page, click a function to see its diff. The map icon in the bar on the
left opens the walkthrough, with Prev and Next buttons. The keyboard works
too: `j` and `k` step through the functions, Space opens one's diff, `n` and
`p` turn the walkthrough's pages, and `/` searches. The `?` at the top right
lists the rest. Ask the agent anything else in the same session.

cgdiff draws one language per pull request: the one most of the changed
source files are in. If others changed too, the agent says so, and can draw
one of those instead.

In Claude Code, the skill pre-approves its own cgdiff command for the turn
that runs it. Reading the results and writing the walkthrough go through your
usual permissions. Codex's default sandbox has no network and can't write to
`~/.cache`, so the agent asks to run cgdiff outside it.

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
5. **Draw** the changes, with up to three unchanged callers each, grouped by
   package. Each function's source is embedded from both revisions. Tests are
   hidden until asked for, and an unchanged function is hidden whenever the
   view leaves it connected to no change.
6. **Trace to the public API.** cgdiff walks callers back from each change,
   following an interface method to its implementations. It stops at public
   functions and skips tests. Each public function it reaches keeps its
   shortest chain, which the viewer shows on request.
7. **Walk through.** The agent reads the pull request's description and
   `diff.json`, the data the page draws, and writes the walkthrough as
   `AGENTS.md` in the output directory describes.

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

## What it reads, writes and downloads

cgdiff never builds or runs the repository's code. It reads the pull
request's commits from the current directory's repository if that has them,
without touching its worktrees, and otherwise fetches just those two commits.

It writes:

- `~/.cache/cgdiff` (or `$CGDIFF_CACHE`): a snapshot and a CodeQL database
  per commit, the fetched commits, and Java and C# dependencies. It can grow
  to several gigabytes, and you can delete it at any time.
- A directory under the system's temporary directory, named after the
  repository and pull request: `viewer.html`, `diff.json` (the data it
  draws), and `AGENTS.md` and `walkthrough.js` for the walkthrough. Running
  the skill again on the same commits keeps the walkthrough. `viewer.html`
  embeds the absolute paths of the cache and the checkout, for links that
  open lines in Zed, so check it before sharing.

Python, TypeScript and Ruby extraction use no network, and CodeQL's libraries
ship in the bundle. Otherwise:

| What | When | How much |
|---|---|---|
| Java dependencies (Maven Central) | The first Java database on a machine | About 430 jars (830 MB) for sdk-java, which CodeQL guesses from imports. They are kept in `<cache>/java/deps`, so later databases download only new ones. |
| C# packages (nuget.org) | Each C# database | About 1.5 GB for sdk-dotnet the first time, kept in `<cache>/csharp/deps`. Later builds check nuget.org and download only new packages. |
| Rust crates (crates.io) | Only for crates missing from Cargo's cache | The workspace's dependencies, into `~/.cargo/registry`, as `cargo fetch` would. Nothing on a machine that has built the repository. |
| Go modules (module proxy) | Only for modules missing from the module cache | Nothing on a machine that has built the repository. Go may also download a newer toolchain if `go.mod` asks for one. |
| Pull request (GitHub API) | Each run | Two requests, for the title and the commits, through the `gh` CLI if it is signed in, otherwise to the REST API without credentials. The agent also reads the pull request's description. |
| Pull request commits (GitHub) | When the current directory's repository doesn't have them and they aren't cached | The two commits, without history, into `<cache>/repos` |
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
  `cgdiff/languages.py`).
- GitHub's pull request page has anchors only for the lines its diff shows, so
  links to other lines open the file at the commit.
- CodeQL 2.27's Go extractor crashes on generic blank functions
  (`func _[T any]()`), so cgdiff renames them in the snapshot first.

## Development

- `python3 -m unittest` runs cgdiff's tests.
- `claude --plugin-dir .` loads your checkout as the plugin for one session.
- [docs/cli.md](docs/cli.md) covers running cgdiff without an agent, and
  having other agents write walkthroughs.
