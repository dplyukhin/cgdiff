# Writing a walkthrough of this change

`viewer.html` draws how a change alters a call graph, from the data in
`diff.json`. A walkthrough is a series of pages that the viewer shows in its
side bar, under a map icon in the activity bar on the left. Each page is
Markdown. Turning to it selects the functions it is about and centers the
graph on them, and its links to lines of code open those lines in the graph.

To write one, replace `null` in `walkthrough.js`, in this directory, with an
array of pages, keeping the comment above it, then reload `viewer.html`:

```js
CGDIFF_WALKTHROUGH = [
  {"text": "## What changed\n\nMarkdown ...", "selection": []},
  {"text": "...", "selection": ["<function id>", "<package>", "<file path>"]}
];
```

It is a script rather than a JSON file because a page opened from disk cannot
read other files, but it can load a script next to it.

Each page has:

- `text`: GitHub-flavoured Markdown. A fenced code block is highlighted if it
  names a language by highlight.js's name for it (`go`, `java`, `python`,
  `typescript`, `rust`, `csharp`, `ruby`, `json`, `yaml`, `shell`, `diff`,
  ...). Links to lines of code (below) show those lines in the graph; other
  links open in a new tab.
- `selection`: the functions to select and center the graph on. Each item is
  a function's id (`nodes[].id` in `diff.json`), a package (`nodes[].grp`), or
  a repository-relative file (`nodes[].file`); a package or file stands for
  its functions. With an empty list, the page clears the selection and the
  view stays where it is.

## Links to lines of code

A link to `#<file>:<line>` or `#<file>:<first>-<last>` points at lines of the
head, the change's version of a repository-relative file. Put `base:` before
the file for lines of the base. Clicking the link puts the cursor on the
function that holds the lines, opens its diff, and highlights them:

```markdown
[`Retry`](#retry/policy.go:42) now [checks the deadline](#retry/policy.go:57-60)
before it sleeps. Before, it [slept first](#base:retry/policy.go:51-53).
```

- To point at a diff hunk, link the range of its head lines. The card shows
  the base's lines beside them and highlights both, so a hunk that replaces
  lines needs no `base:` link. Use `base:` for lines only the base has: a
  hunk that only removes lines, or a removed function. Unchanged functions
  have only head lines.
- To point at a call, link its call site: each edge in `diff.json` lists its
  `sites` (see below).
- A link opens in the graph when its first line is in the source of a
  function in `diff.json`: a node whose `code.new` (or `code.old`, for
  `base:`) has that `file`, with the line between `start` and
  `start + len(lines) - 1`. A link to other lines opens them on GitHub, at
  the right commit, or shows as plain text if the repository is not on
  GitHub. So link declarations outside functions (types, fields, constants),
  and files the graph does not draw (other modules, files that are not code),
  the same way rather than by URL.
- If a view setting hides the function, as it hides tests at first, clicking
  the link turns that setting on.
- Clicking a link to a function outside the page's selection adds it to the
  selection, so select every function a page links to.

## Checking it

Under each page, the viewer lists selection items it cannot find, and functions
that its view settings hide (tests, checked-off functions, caller chains up to
the public API), with a button to show them. Before you finish, check that
`walkthrough.js` parses, that each selection item is an `id`, `grp` or `file`
in `diff.json`, and that each link to lines falls in a function's source as
above, unless you meant it to open GitHub. If you can open the page, turn
through every page and follow its links as well.

cgdiff keeps `walkthrough.js` when it is run again for the same commits. For
other commits it moves it aside, to `walkthrough-<old head>.js`.

## What to write

The walkthrough teaches the reader enough about the change to answer these
questions in their own words:

1. What problem does the change solve, and why is that problem worth solving?
2. How does the change solve that problem, at a high level?
3. What are the key components involved, what does each do, and how do they
   relate to each other, at a high level?
4. What, if any, are the key design decisions in solving the problem?

Assume the reader knows the problem domain as the project's users do (for a
Temporal SDK, workflows and activities), and can read the language and its
standard library, but may not know how the domain is expressed in this SDK.
Do not assume they know the codebase, any other API, or any build system.

### Before you write

Read the pull request (`meta.url`), whose description often says why the
change was made, then the diff and the source, docs, call sites and tests
around it. Use the base for the existing behavior and the head for the
proposed behavior. `meta.links.zed` in `diff.json` names a directory holding
each side's whole source: `old` for the base, `new` for the head.

`diff.json` holds the source of every function drawn, so it can be large.
Rather than reading it whole, summarize it with a short script (functions by
status and package, changed public functions, added and removed calls) and
read the code of the functions you write about.

### The pages

1. Begin with what the subsystems involved do for the project's users: what
   problems do they solve? Where it helps, show a small sample of code that
   uses the API the change affects, and orient the explanation around it, so
   that the reader knows the API surface the change touches. These pages
   select the API's functions. If the API is not a function the graph draws
   (an option, a field, an interface), link its declaration and select the
   changed functions nearest to it.
2. Then go from that API down to the change's implementation, a step at a
   time, as a debugger would, but in plain language. Link the function that
   is executing at each step, and show what the relevant variables might hold
   for the sample.
   - Make each page understandable before the reader opens the code.
     Introduce each new component, request or flag in plain language: what it
     does, and why it matters to the example.
   - At each call boundary, link the call site and the callee. Say who calls
     whom, what values are passed and where they came from, and, for a call
     that happens later, what event triggers it. One page can step quickly
     through several calls that matter little to the change, with a link for
     each.
   - Have each page select the functions it steps through, and call them by
     the names the graph draws (`short`). Select tests and caller chains,
     which the viewer hides at first, only on pages about them.
   - If the change touches several separate paths (say, one for each kind
     of task), step down each in turn, starting with the one the sample
     takes. Explain what they share once, on a page before the first path
     that needs it. A page on the overall approach can come before the
     first step.
3. As you step through the implementation, point out where the change's
   behavior diverges from the base's, and link the hunks responsible. If the
   change fixes a bug, link the hunk that used to send execution down the bad
   path. Where the change makes a design decision, say what it chose and what
   it chose against.

Use no more than 15 pages. Keep each to about 200 words besides code and
tables, which is about what the side bar shows at once.

## What is in diff.json

- `meta`: `title`, `repo`, `lang`, the `base` and `head` commits, `pr` and
  `url`, `stats` (counts of added, removed and modified functions and calls),
  and `links.zed`, with the directories holding the base's (`old`) and head's
  (`new`) source.
- `nodes`: one per function drawn, with
  - `id`, `grp` (its package), `label`, and `short` (the label drawn)
  - `status`: `added`, `removed`, `modified`, or `context` (unchanged, drawn
    because it calls a change)
  - `public`, `test`, `in_repo` (false for library functions), `chain` (drawn
    only as a caller up to the public API, which the viewer hides by
    default), and `previous_id` when the signature changed
  - `file`, `start` (its first line), and `code`: its source on each side of
    the diff (`old` and `new`, each with `file`, `start` and `lines`). An
    added function has no `old`, a removed one no `new`, and an unchanged
    one only `new`. A changed function also has `rows`, which pair the
    sides' lines: `[old index, new index, changed, ...]`, with an index into
    `lines` or `null`. Library functions have no `code`, and a null `file`.
- `edges`: calls, with `source` and `target` (node ids), `kind` (`added`,
  `removed`, `context`, or `dispatch` from an interface method to an
  implementation), `sites` (`path:line` of each call: base lines for a
  removed call, head lines otherwise), and `chain`.

Only functions the analysis covered are drawn. A changed file can be missing
altogether, for example when it is in another module of the repository.
