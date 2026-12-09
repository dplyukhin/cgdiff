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
    # False for dependencies and the standard library. A callee with no
    # declaration in the analyzed source is still in the repo when its package is.
    in_repo: bool = True
    # Callable from outside the codebase; see `public` in the queries.
    public: bool = False
    # Test code, which the viewer hides unless asked.
    test: bool = False


@dataclass
class CallGraph:
    # Functions declared in the analyzed source, interface and abstract
    # methods included.
    functions: dict[str, Function] = field(default_factory=dict)
    # Call targets not declared in the analyzed source, such as dependencies
    # and the standard library.
    callees: dict[str, Function] = field(default_factory=dict)
    # Call sites ("path:line") per (caller, callee).
    edges: dict[Edge, list[str]] = field(default_factory=dict)
    # (interface or overridden method, implementation): a call to the first
    # may run the second. Only used to trace callers up to the public API.
    overrides: set[Edge] = field(default_factory=set)

    def get(self, fid: str) -> Function | None:
        return self.functions.get(fid) or self.callees.get(fid)
