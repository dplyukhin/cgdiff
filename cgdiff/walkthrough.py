"""The hook for a walkthrough of the diff, which an agent writes next to the viewer."""
from __future__ import annotations

import json
from pathlib import Path

INSTRUCTIONS = Path(__file__).parent / "walkthrough.md"
STUB = ("// A walkthrough of this change, shown under the map icon in viewer.html's\n"
        "// activity bar. AGENTS.md says how to write one.\n"
        "CGDIFF_WALKTHROUGH = null;\n")


def commits(out: Path) -> tuple[str, str] | None:
    """The base and head of the diff already in `out`, if there is one."""
    try:
        meta = json.loads((out / "diff.json").read_text())["meta"]
        return meta["base"], meta["head"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def prepare(out: Path, previous: tuple[str, str] | None, current: tuple[str, str], log) -> None:
    """Write the instructions for agents, and an empty walkthrough unless
    `out` has one for these commits. One for other commits is moved aside."""
    (out / "AGENTS.md").write_text(INSTRUCTIONS.read_text())
    walk = out / "walkthrough.js"
    if walk.exists() and walk.read_text() != STUB:
        if previous is None or previous == current:
            return
        aside = out / f"walkthrough-{previous[1][:7]}.js"
        walk.rename(aside)
        log(f"moved the walkthrough for {previous[1][:12]} to {aside}")
    walk.write_text(STUB)
