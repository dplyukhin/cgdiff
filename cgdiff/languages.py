"""Per-language settings.

Supporting a language takes a query at queries/<name>/callgraph.ql that emits
the `functions`, `edges` and `files` result sets, plus an entry here.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

QUERIES = Path(__file__).parent / "queries"

# Prefix of names given to Go blank functions; see prepare_go.
BLANK_PREFIX = "_cgdiffBlank"


@dataclass(frozen=True)
class Language:
    name: str
    create_args: tuple[str, ...]
    extension: str
    # Regexes over repo-relative paths. Matching functions are dropped and
    # matching files do not count toward extraction coverage.
    exclude: tuple[str, ...]
    prepare: Callable[[Path], None] | None = None

    @property
    def query_dir(self) -> Path:
        return QUERIES / self.name


def prepare_go(src: Path) -> None:
    """Rename generic blank functions (`func _[T any]()`).

    The CodeQL 2.27 Go extractor aborts on them and silently drops every
    package it has not reached yet. Applied to both sides of a diff, and the
    renamed functions are dropped on load, so this cannot show up in results.
    """
    for path in src.rglob("*.go"):
        text = path.read_text()
        if "\nfunc _[" not in text:
            continue
        tag = zlib.crc32(str(path.relative_to(src)).encode())
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("func _["):
                lines[i] = f"func {BLANK_PREFIX}{tag}_{i}[" + line[len("func _["):]
        path.write_text("\n".join(lines))


LANGUAGES = {
    "go": Language(
        name="go",
        # Only the root module; nested modules (test/, contrib/*) are separate.
        create_args=("--language=go", "--command=go build ./..."),
        extension=".go",
        exclude=(r"_test\.go$", r"^mocks/", r"^test/", r"^contrib/", r"^internal/cmd/",
                 r"^\.github/"),
        prepare=prepare_go,
    ),
    "java": Language(
        name="java",
        # No build needed. Generated sources (protos) are absent, so calls into
        # them do not resolve.
        create_args=("--language=java", "--build-mode=none"),
        extension=".java",
        exclude=(r"/src/test/", r"/src/jmh/", r"^temporal-test-server/"),
    ),
}
