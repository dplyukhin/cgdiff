# Running cgdiff yourself

The skill runs cgdiff, a Python command that needs only the standard library.
You can also run it from a clone of this repository, with the same
[requirements](../README.md#install) as the skill:

```sh
python3 -m cgdiff --pr https://github.com/temporalio/sdk-go/pull/2955
```

cgdiff prints where it wrote `viewer.html`; open it in a browser.

- `--pr URL` compares the pull request's head with its merge base, as
  GitHub's diff does. It reads the commits from `--repo`, or the current
  directory, or else fetches just those two commits into the cache. Line links
  open in the pull request's diff on GitHub.
- Without a pull request, name the commits: `--repo PATH --base REV --head
  REV`. Adding `--pr NUMBER` still points line links at that pull request.
- `--lang` picks the language to draw: `go`, `java`, `python`, `typescript`
  (which includes JavaScript), `csharp`, `ruby` or `rust`. By default it is
  the language that most of the changed source files are in.
- `--codeql` defaults to `$CODEQL`, then `codeql` on `PATH`.
- `--cache` defaults to `$CGDIFF_CACHE`, then `~/.cache/cgdiff`.
- `--out` defaults to a directory under the system's temporary directory,
  named after the repository and pull request.
- `--exclude REGEX` ignores more files, and `--context-callers N` sets how
  many unchanged callers each change shows (3 by default). `--help` lists the
  rest.

## Walkthroughs from other agents

Any coding agent can write a walkthrough without the skill: point it at the
output directory and ask for one. The `AGENTS.md` there tells it how: it fills
in `walkthrough.js` with pages of Markdown, each naming the functions to center
the graph on. Reload the viewer (the `r` key does), and the map icon in the bar
on the left opens the pages.
