# Writing a walkthrough of this change

`viewer.html` draws how a change alters a call graph, from the data in
`diff.json`. A walkthrough is a series of pages that the viewer shows in its
side bar, under a map icon in the activity bar on the left. Each page is
Markdown, and turning to it selects the functions it is about and centers the
graph on them.

To write one, replace `null` in `walkthrough.js`, in this directory, with an
array of pages, then reload `viewer.html`:

```js
CGDIFF_WALKTHROUGH = [
  {"text": "## What changed\n\nMarkdown ...", "selection": []},
  {"text": "...", "selection": ["<function id>", "<package>", "<file path>"]}
];
```

It is a script rather than a JSON file because a page opened from disk cannot
read other files, but it can load a script next to it.

Each page has:

- `text`: GitHub-flavoured Markdown. Fenced code blocks that name a language
  are highlighted, and links open in a new tab.
- `selection`: the functions to select and center the graph on. Each item is
  a function's id (`nodes[].id` in `diff.json`), a package (`nodes[].grp`), or
  a repository-relative file (`nodes[].file`); a package or file stands for
  its functions. With an empty list, the page clears the selection and the
  view stays where it is.

Under each page, the viewer lists selection items it cannot find, and functions
that its view settings hide (tests, checked-off functions, caller chains up to
the public API), with a button to show them. Before you finish, check that
`walkthrough.js` parses and that each selection item is an `id`, `grp` or
`file` in `diff.json`. If you can open the page, turn through every page as well.

cgdiff keeps `walkthrough.js` when it is run again for the same commits. For
other commits it moves it aside, to `walkthrough-<old head>.js`.

## What to write

Write for a reviewer who knows the repository but not this change, and who
has the code open beside your pages.

- Open with what the change does and why, and how it is organized, on a page
  that selects the main packages or nothing. The pull request's description
  often says why.
- Then give each part of the change a page, in an order a reviewer can
  follow: usually from the public API or entry point inward, or along the
  data's path. Have each page select the few functions it discusses, and
  call them by the names the graph draws (`short`).
- Explain what behaves differently and what that means for callers, rather
  than restating the diff, which the viewer shows. Point out what deserves a
  careful look: changed public behavior, removed calls, error handling,
  concurrency, compatibility.
- Close with the tests: what the change covers and what it leaves out.
- Keep each page to about a screenful. Most changes need 4 to 10 pages.

`diff.json` holds the source of every function drawn, so it can be large.
Rather than reading it whole, summarize it with a short script (functions by
status and package, changed public functions, added and removed calls) and
read the code of the functions you write about.

## What is in diff.json

- `meta`: `title`, `repo`, `lang`, the `base` and `head` commits, `pr`, and
  `stats` (counts of added, removed and modified functions and calls).
- `nodes`: one per function drawn, with
  - `id`, `grp` (its package), `label`, and `short` (the label drawn)
  - `status`: `added`, `removed`, `modified`, or `context` (unchanged, drawn
    because it calls a change)
  - `public`, `test`, `in_repo` (false for library functions), `chain` (drawn
    only as a caller up to the public API, which the viewer hides by
    default), and `previous_id` when the signature changed
  - `file`, `start` (its first line), and `code`: its source on each side of
    the diff (`old` and `new`, each with `file`, `start` and `lines`)
- `edges`: calls, with `source` and `target` (node ids), `kind` (`added`,
  `removed`, `context`, or `dispatch` from an interface method to an
  implementation), `sites` (`path:line` of each call), and `chain`.
