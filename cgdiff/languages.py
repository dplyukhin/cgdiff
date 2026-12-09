"""Per-language settings.

Supporting a language takes a query at queries/<name>/callgraph.ql that emits
the `functions`, `edges`, `files`, `public` and `overrides` result sets (and,
optionally, `tests`), plus an entry here.
"""
from __future__ import annotations

import json
import re
import shutil
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

QUERIES = Path(__file__).parent / "queries"

# Prefix of names given to Go blank functions; see prepare_go.
BLANK_PREFIX = "_cgdiffBlank"


@dataclass(frozen=True)
class Language:
    # Also the viewer's highlight.js language.
    name: str
    create_args: tuple[str, ...]
    extensions: tuple[str, ...]
    # Regexes over repo-relative paths. Matching functions are dropped and
    # matching files do not count toward extraction coverage.
    exclude: tuple[str, ...]
    # Regexes over repo-relative paths of test code, which the viewer hides
    # unless asked. A query can also name test functions in a `tests` result set.
    tests: tuple[str, ...] = ()
    prepare: Callable[[Path], None] | None = None
    # Extractor option naming a directory for downloaded dependencies, which
    # cgdiff shares across commits so they are fetched once.
    dependency_dir_option: str | None = None
    # Environment for `codeql database create`, for extractor settings that
    # have no --extractor-option.
    env: dict[str, str] = field(default_factory=dict)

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
        # The traced command only names the packages: the extractor loads
        # them itself, tests included, and `go test -n` prints the build
        # rather than running it. `go build` would leave the tests out.
        create_args=("--language=go", "--command=go test -n ./...",
                     "--extractor-option=go.extract_tests=true"),
        extensions=(".go",),
        exclude=(r"^mocks/", r"^test/", r"^contrib/", r"^internal/cmd/", r"^\.github/"),
        tests=(r"_test\.go$",),
        prepare=prepare_go,
    ),
    "java": Language(
        name="java",
        # No build needed. Generated sources (protos) are absent, so calls into
        # them do not resolve.
        create_args=("--language=java", "--build-mode=none"),
        extensions=(".java",),
        exclude=(r"/src/jmh/", r"^temporal-test-server/"),
        tests=(r"/src/test/",),
        # Without a build, the extractor guesses dependencies from imports and
        # downloads them from Maven Central: about 430 jars (830 MB) for
        # sdk-java, on every database build unless they are kept.
        dependency_dir_option="java.buildless_dependency_dir",
    ),
    "python": Language(
        name="python",
        # No build and no dependency install: CodeQL extracts the source files
        # only. Generated protobuf, gRPC and Nexus bindings are left out.
        create_args=("--language=python",),
        extensions=(".py",),
        exclude=(r"^temporalio/api/", r"^temporalio/bridge/proto/", r"_pb2(_grpc)?\.py$",
                 r"^temporalio/bridge/services_generated\.py$", r"^temporalio/bridge/_visitor\.py$",
                 r"^temporalio/nexus/system/workflow_service/", r"^temporalio/nexus/notifications/",
                 r"^scripts/", r"^\.github/"),
        # pytest finds tests by these names; temporalio/testing is public API.
        tests=(r"(^|/)tests?/", r"(^|/)test_[^/]*\.py$", r"_test\.py$", r"(^|/)conftest\.py$"),
    ),
    "typescript": Language(
        name="typescript",
        # No build: the extractor parses with its own TypeScript compiler,
        # run by the Node.js on PATH. Checked-in JavaScript is source; build
        # output is ignored by git, and lib/ or dist/ JavaScript is skipped.
        create_args=("--language=javascript",),
        extensions=(".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"),
        exclude=(r"(^|/)node_modules/", r"\.d\.[cm]?ts$", r"(^|/)(lib|dist|build)/.*\.[cm]?jsx?$",
                 r"(^|/)generated/", r"\.generated\.[cm]?[jt]sx?$",
                 r"^(packages/[^/]+/)?scripts/", r"^packages/docs/", r"^\.github/"),
        # packages/test and the private test-* packages; packages/testing is public API.
        tests=(r"(^|/)(test|tests|__tests__|test-[^/]+)/", r"\.(test|spec)\.[cm]?[jt]sx?$"),
    ),
    "rust": Language(
        name="rust",
        # No build. The extractor loads the Cargo workspace, which fetches the
        # crates it needs into Cargo's cache, but by default it also runs every
        # build script and compiles proc macros, running the repository's code.
        # A no-op build-script command turns off both, so code that build
        # scripts or proc macros generate (protobuf bindings, serde derives)
        # is missing.
        create_args=("--language=rust",),
        env={"CODEQL_EXTRACTOR_RUST_OPTION_BUILD_SCRIPT_COMMAND":
             json.dumps([shutil.which("true") or "true"])},
        extensions=(".rs",),
        exclude=(r"(^|/)target/", r"^\.github/"),
        # Integration tests and benchmarks; the query finds #[test] functions
        # and test modules elsewhere.
        tests=(r"(^|/)tests/", r"(^|/)benches/"),
    ),
    "csharp": Language(
        name="csharp",
        # No build, but the extractor restores the solution's NuGet packages
        # for type information: about 1.5 GB for sdk-dotnet, kept for reuse.
        # The protobuf bindings are still extracted, so calls into them show
        # as external, but they are most of the code and are not drawn.
        create_args=("--language=csharp", "--build-mode=none"),
        extensions=(".cs",),
        exclude=(r"(^|/)(bin|obj)/", r"\.(g|g\.i|designer|Designer)\.cs$",
                 r"^src/Temporalio/Api/", r"^src/Temporalio/Bridge/Api/"),
        # Test projects: tests/, Foo.Tests/, Foo.IntegrationTests/.
        tests=(r"(^|/)tests?/", r"(^|/)[^/]*\.[A-Za-z]*Tests?/"),
        dependency_dir_option="csharp.buildless_dependency_dir",
    ),
    "ruby": Language(
        name="ruby",
        # Parsed only: no build, no bundler, nothing downloaded. The Rust
        # extension's build script, code generators, benchmarks and the gem
        # smoke test are tooling.
        create_args=("--language=ruby",),
        extensions=(".rb",),
        exclude=(r"^\.github/", r"^temporalio/ext/", r"^temporalio/extra/", r"^temporalio/smoke_test/"),
        tests=(r"(^|/)(test|spec)/", r"_(test|spec)\.rb$"),
    ),
}


def source_counts(paths: Iterable[str]) -> Counter[str]:
    """How many of `paths` are source files of each language, leaving out
    those its settings exclude (generated code, tooling)."""
    counts: Counter[str] = Counter()
    for path in paths:
        for lang in LANGUAGES.values():
            if path.endswith(lang.extensions) and not any(re.search(p, path) for p in lang.exclude):
                counts[lang.name] += 1
    return counts
