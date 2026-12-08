"""The language-independent call graph that every query is normalized into."""
from __future__ import annotations

from dataclasses import dataclass, field

Edge = tuple[str, str]


@dataclass(frozen=True)
class Function:
    id: str
    grp: str
    label: str
    file: str | None = None
    start: int = 0
    end: int = 0
    # False for dependencies and the standard library. Bodiless callees such as
    # interface methods are still in the repo when their package is.
    in_repo: bool = True


@dataclass
class CallGraph:
    # Functions with a body in the analyzed source.
    functions: dict[str, Function] = field(default_factory=dict)
    # Call targets without a body in the analyzed source.
    callees: dict[str, Function] = field(default_factory=dict)
    # Call sites ("path:line") per (caller, callee).
    edges: dict[Edge, list[str]] = field(default_factory=dict)

    def get(self, fid: str) -> Function | None:
        return self.functions.get(fid) or self.callees.get(fid)
