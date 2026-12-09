---
name: walkthrough
description: Draws how a GitHub pull request changes its repository's call graph, as an interactive page, and writes a walkthrough of the change that the page shows beside the graph. Use when the user asks to walk through, explain or review a pull request, or to see its call graph, in Go, Java, Python, TypeScript or JavaScript, C#, Ruby or Rust.
argument-hint: <pull request URL>
allowed-tools: Bash(${CLAUDE_SKILL_DIR}/scripts/cgdiff *)
---

# Pull request walkthrough

cgdiff builds CodeQL databases of a pull request's base and head, and draws
the functions and calls the change adds, removes or modifies, their callers,
and the public API that reaches them, in `viewer.html`. You then write a
walkthrough: pages of Markdown that the viewer shows in its side bar, which
teach the reader the change, from the API it affects down to its
implementation. Each page centers the graph on the functions it discusses,
and its links to lines of code open those lines in the graph.

`scripts/cgdiff`, in the directory that holds this file, runs cgdiff. Call it
by its absolute path and on its own, with no `cd` before it, no environment
variables in front of it and no pipe after it: that is the command this skill
pre-approves in Claude Code.

## 1. Draw the graph

The user names a GitHub pull request. If they give only a number, build its
URL from the current repository's `origin` remote. Then run:

```sh
<this skill's directory>/scripts/cgdiff --pr <pull request URL>
```

- cgdiff needs the CodeQL CLI, from `$CODEQL` or `codeql` on `PATH`. If it
  reports that CodeQL is missing, stop and tell the user to install the
  CodeQL bundle from https://github.com/github/codeql-action/releases and set
  `CODEQL` to the `codeql` inside it. Don't download it yourself: it is large.
- The first run for a repository can take several minutes, mostly to build
  the two databases, and can outlast a 10-minute timeout. Later runs reuse what
  they can. Run it in the background if you can.
- It uses the network (GitHub's API, the pull request's commits if nothing
  local has them, and the dependencies that Go, Java, Rust and C# extraction
  download) and writes to `~/.cache/cgdiff` and the temporary directory. If a
  sandbox blocks either, ask the user to let it run outside the sandbox rather
  than retrying inside it.
- It never builds or runs the repository's code.
- It draws the language most of the changed source files are in. If it says
  other languages changed too, tell the user, and run it again with
  `--lang <name>` if they want one of those.
- If it fails, show the user its error, which says what to change.
- Its last lines name the output directory.

If the user asked only for the graph, skip to step 3.

## 2. Write the walkthrough

Read `AGENTS.md` in the output directory and follow it. It says what the
walkthrough should teach and how, how to write `walkthrough.js` and link
lines of code, and what `diff.json` holds.
Read the pull request's title and description as well, with `gh pr view
<URL>` or GitHub's API: they often say why the change was made.

## 3. Show it

Open `viewer.html` from the output directory in the browser (`open` on macOS,
`xdg-open` on Linux) and give the user its path, with a summary of the change
in two or three sentences. If the page was already open, they need to reload
it, which the `r` key does. Tell them that clicking a function shows its
diff, that the map icon in the bar on the left opens the walkthrough, whose
links to code open those lines in the graph, and that `?` lists the
shortcuts.
