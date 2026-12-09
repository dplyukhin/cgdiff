import io
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import dataclasses
import hashlib

from cgdiff import links, pullrequest, render, sources, walkthrough
from cgdiff.__main__ import choose_language, parse_args
from cgdiff.extract import ExtractionError, build_database, check_coverage, excluder, load
from cgdiff.graphdiff import add_public_chains, changed_lines, diff, parse_hunks, slice_view
from cgdiff.languages import BLANK_PREFIX, LANGUAGES, prepare_go, source_counts
from unittest import mock

from cgdiff.model import CallGraph, Function


def graph(functions, edges, callees=()):
    g = CallGraph()
    for fid, start, end in functions:
        g.functions[fid] = Function(fid, "pkg", fid.split(".", 1)[1], "a.java", start, end)
    for fid in callees:
        g.callees[fid] = Function(fid, "java.lang", fid, in_repo=False)
    g.edges = {e: [f"a.java:{i + 1}"] for i, e in enumerate(edges)}
    return g


class ParseHunksTest(unittest.TestCase):
    def test_old_and_new_lines(self):
        old, new = parse_hunks(
            "diff --git a/x.go b/x.go\n"
            "--- a/x.go\n"
            "+++ b/x.go\n"
            "@@ -3 +3,2 @@ func f() {\n"
            "-a\n+b\n+c\n"
            "@@ -10,2 +11,0 @@\n"
            "-d\n-e\n")
        self.assertEqual(old, {"x.go": {3, 10, 11}})
        self.assertEqual(new, {"x.go": {3, 4}})

    def test_removed_line_that_looks_like_a_header(self):
        old, new = parse_hunks(
            "diff --git a/q.sql b/q.sql\n"
            "--- a/q.sql\n"
            "+++ b/q.sql\n"
            "@@ -1 +1 @@\n"
            "--- a comment\n"
            "+++ another\n"
            "@@ -5 +5 @@\n"
            "-x\n+y\n")
        self.assertEqual(old, {"q.sql": {1, 5}})
        self.assertEqual(new, {"q.sql": {1, 5}})

    def test_added_and_renamed_files(self):
        old, new = parse_hunks(
            "diff --git a/n.go b/n.go\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/n.go\n"
            "@@ -0,0 +1,2 @@\n+x\n+y\n"
            "diff --git a/old.go b/new.go\n"
            "--- a/old.go\n"
            "+++ b/new.go\n"
            "@@ -5 +5 @@\n-p\n+q\n")
        self.assertEqual(old, {"old.go": {5}})
        self.assertEqual(new, {"n.go": {1, 2}, "new.go": {5}})


class LoadTest(unittest.TestCase):
    def test_load(self):
        tables = {
            "functions": [
                ["p.A.run()", "p", "A.run()", "src/main/A.java", "1", "9"],
                ["p.T.t()", "p", "T.t()", "src/test/T.java", "1", "9"],
                [f"p.{BLANK_PREFIX}1_2", "p", f"{BLANK_PREFIX}1_2", "src/main/A.java", "10", "12"],
            ],
            "edges": [
                ["p.A.run()", "p.I.go()", "p", "I.go()", "src/main/A.java", "3"],
                ["p.A.run()", "p.I.go()", "p", "I.go()", "src/main/A.java", "2"],
                ["p.A.run()", "java.lang.String.trim()", "java.lang", "String.trim()", "src/main/A.java", "4"],
                ["p.A.run()", "p.A.run()", "p", "A.run()", "src/main/A.java", "5"],
                ["p.T.t()", "p.A.run()", "p", "A.run()", "src/test/T.java", "2"],
            ],
            "files": [],
            "public": [["p.A.run()"], ["p.I.go()"], ["p.J.idle()"], ["java.lang.String.trim()"]],
            "overrides": [
                ["p.A.run()", "p.J.idle()", "p", "J.idle()"],
                ["p.A.run()", "java.lang.Runnable.run()", "java.lang", "Runnable.run()"],
                ["p.T.t()", "p.J.idle()", "p", "J.idle()"],
            ],
        }
        g = load(tables, excluder([r"^gen/"]), excluder([r"^src/test/"]))
        self.assertEqual(set(g.functions), {"p.A.run()", "p.T.t()"})
        self.assertTrue(g.functions["p.T.t()"].test)
        self.assertFalse(g.functions["p.A.run()"].test)
        self.assertEqual(g.edges, {
            ("p.A.run()", "p.I.go()"): ["src/main/A.java:2", "src/main/A.java:3"],
            ("p.A.run()", "java.lang.String.trim()"): ["src/main/A.java:4"],
            ("p.T.t()", "p.A.run()"): ["src/test/T.java:2"],
        })
        self.assertTrue(g.callees["p.I.go()"].in_repo)
        self.assertFalse(g.callees["java.lang.String.trim()"].in_repo)
        # Interfaces outside the repo add nothing.
        self.assertEqual(g.overrides, {("p.J.idle()", "p.A.run()"), ("p.J.idle()", "p.T.t()")})
        # Without a test path, a query's `tests` result set marks tests too.
        g = load({**tables, "tests": [["p.T.t()"]]}, excluder([]))
        self.assertTrue(g.functions["p.T.t()"].test)
        g = load(tables, excluder([r"/src/test/", r"^src/test/"]))
        self.assertEqual(set(g.functions), {"p.A.run()"})
        self.assertTrue(g.functions["p.A.run()"].public)
        self.assertTrue(g.callees["p.I.go()"].public)
        self.assertTrue(g.callees["p.J.idle()"].public)
        self.assertFalse(g.callees["java.lang.String.trim()"].public)

    def test_java_dependencies_are_kept_across_commits(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("cgdiff.extract.run") as run:
            db = Path(d) / "java" / "abc" / "db"
            db.parent.mkdir(parents=True)
            build_database("codeql", LANGUAGES["java"], Path(d) / "java" / "abc" / "src", db)
        args = [str(a) for a in run.call_args.args[0]]
        self.assertIn(f"--extractor-option=java.buildless_dependency_dir={Path(d) / 'java' / 'deps'}",
                      args)

    def test_rust_runs_no_build_scripts(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("cgdiff.extract.run") as run:
            db = Path(d) / "rust" / "abc" / "db"
            db.parent.mkdir(parents=True)
            build_database("codeql", LANGUAGES["rust"], db.parent / "src", db)
            env = run.call_args.kwargs["env"]
            self.assertEqual(json.loads(env["CODEQL_EXTRACTOR_RUST_OPTION_BUILD_SCRIPT_COMMAND"])[0]
                             .rsplit("/", 1)[-1], "true")
            # A database built with other settings is rebuilt.
            (db.parent / "db.complete").write_text("--language=rust")
            run.reset_mock()
            build_database("codeql", LANGUAGES["rust"], db.parent / "src", db)
            run.assert_called_once()
            run.reset_mock()
            build_database("codeql", LANGUAGES["rust"], db.parent / "src", db)
            run.assert_not_called()


class CoverageTest(unittest.TestCase):
    def test_low_coverage_fails(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)
            for name in ("a.go", "b.go", "c_test.go", "mocks/m.go"):
                (src / name).parent.mkdir(exist_ok=True)
                (src / name).write_text("package p\n")
            go = LANGUAGES["go"]
            excluded = excluder(go.exclude)
            # Tests count; excluded paths do not.
            self.assertEqual(check_coverage(go, src, {"a.go", "b.go", "c_test.go"}, excluded), 1.0)
            with self.assertRaisesRegex(ExtractionError, "extracted 67% .* c_test.go"):
                check_coverage(go, src, {"a.go", "b.go"}, excluded)


class PrepareGoTest(unittest.TestCase):
    def test_renames_only_blank_generic_functions(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.go"
            f.write_text("package p\n\nfunc _[T any]() {}\nfunc _() {}\nfunc f[T any]() {}\n")
            prepare_go(Path(d))
            lines = f.read_text().split("\n")
            self.assertRegex(lines[2], rf"^func {BLANK_PREFIX}\d+_2\[T any\]\(\) {{}}$")
            self.assertEqual(lines[3:5], ["func _() {}", "func f[T any]() {}"])


class DiffTest(unittest.TestCase):
    def setUp(self):
        self.base = graph(
            [("p.A.a(int)", 1, 5), ("p.A.b()", 10, 15), ("p.A.c()", 20, 25),
             ("p.A.gone()", 30, 35), ("p.A.caller()", 40, 45)],
            [("p.A.a(int)", "p.A.b()"), ("p.A.b()", "p.A.gone()"),
             ("p.A.caller()", "p.A.b()")])
        self.head = graph(
            [("p.A.a(int,String)", 1, 5), ("p.A.b()", 10, 16), ("p.A.c()", 20, 25),
             ("p.A.fresh()", 30, 35), ("p.A.caller()", 40, 45)],
            [("p.A.a(int,String)", "p.A.b()"), ("p.A.b()", "p.A.fresh()"),
             ("p.A.fresh()", "java.lang.String.trim()"), ("p.A.caller()", "p.A.b()")],
            callees=["java.lang.String.trim()"])
        self.d = diff(self.base, self.head, {"a.java": {12}}, {"a.java": {12, 13}})

    def test_functions(self):
        self.assertEqual(self.d.renamed, {"p.A.a(int)": "p.A.a(int,String)"})
        self.assertEqual(self.d.added, {"p.A.fresh()"})
        self.assertEqual(self.d.removed, {"p.A.gone()"})
        self.assertEqual(self.d.modified, {"p.A.b()", "p.A.a(int,String)"})

    def test_edges_follow_signature_changes(self):
        self.assertEqual(self.d.added_edges, {("p.A.b()", "p.A.fresh()"),
                                              ("p.A.fresh()", "java.lang.String.trim()")})
        self.assertEqual(self.d.removed_edges, {("p.A.b()", "p.A.gone()")})

    def test_ambiguous_overloads_are_not_paired(self):
        base = graph([("p.A.f(int)", 1, 2), ("p.A.f(long)", 3, 4)], [])
        head = graph([("p.A.f(String)", 1, 2)], [])
        d = diff(base, head, {}, {})
        self.assertEqual(d.renamed, {})
        self.assertEqual(d.removed, {"p.A.f(int)", "p.A.f(long)"})

    def test_slice(self):
        view = slice_view(self.base, self.head, self.d, context_callers=3)
        status = {fid: n.status for fid, n in view.nodes.items()}
        self.assertEqual(status, {
            "p.A.a(int,String)": "modified", "p.A.b()": "modified", "p.A.fresh()": "added",
            "p.A.gone()": "removed", "p.A.caller()": "context",
            "java.lang.String.trim()": "context"})
        self.assertEqual(view.nodes["p.A.a(int,String)"].previous_id, "p.A.a(int)")
        kinds = {(e.source, e.target): e.kind for e in view.edges}
        self.assertEqual(kinds[("p.A.b()", "p.A.gone()")], "removed")
        self.assertEqual(kinds[("p.A.caller()", "p.A.b()")], "context")
        self.assertEqual(kinds[("p.A.a(int,String)", "p.A.b()")], "context")
        self.assertNotIn("p.A.c()", status)


class RenderTest(unittest.TestCase):
    def setUp(self):
        base = graph([("p.A.f(List<String>)", 1, 2), ("p.A.g()", 3, 4)], [])
        head = graph([("p.A.f(List<String>,int)", 1, 2), ("p.A.g()", 3, 4)],
                     [("p.A.g()", "p.A.f(List<String>,int)")])
        self.view = slice_view(base, head, diff(base, head, {}, {}))

    def test_overloads_keep_parameters_without_type_arguments(self):
        g = graph([("p.A.f(Map<K,List<V>>)", 1, 2), ("p.A.f(int)", 3, 4), ("p.A.g(int)", 5, 6)], [])
        labels = render.short_labels(slice_view(CallGraph(), g, diff(CallGraph(), g, {}, {})))
        self.assertEqual(labels, {"p.A.f(Map<K,List<V>>)": "A.f(Map)", "p.A.f(int)": "A.f(int)",
                                  "p.A.g(int)": "A.g(…)"})

    def test_viewer_embeds_data_safely(self):
        data = render.view_data(self.view, {"title": "</script><b>x</b>", "stats": {}})
        html = render.viewer_html(data)
        self.assertNotIn(render.DATA_PLACEHOLDER, html)
        self.assertEqual(html.count("</script>"), html.count("<script"))
        payload = re.search(r"const DATA = (.*);\n", html).group(1)
        self.assertEqual(json.loads(payload)["meta"]["title"], "</script><b>x</b>")


class SourcesTest(unittest.TestCase):
    def test_side_by_side_pads_unpaired_lines(self):
        self.assertEqual(sources.side_by_side(["a", "b", "c"], ["a", "B", "B2", "c"]), [
            [0, 0, 0],
            [1, 1, 1],
            [None, 2, 1],
            [2, 3, 0],
        ])
        self.assertEqual(sources.side_by_side([], ["x", "y"]), [[None, 0, 1], [None, 1, 1]])

    def test_word_changes(self):
        # Changed tokens, with the spaces between neighbouring ones joined in.
        self.assertEqual(sources.word_changes("return f(a, b)", "return f(a, c)"), ([[12, 13]], [[12, 13]]))
        self.assertEqual(sources.word_changes("x := old thing()", "x := new stuff()"), None)
        self.assertEqual(sources.word_changes("go a(b) // x", "go a(c d) // x"), ([[5, 6]], [[5, 8]]))
        # Inserted words leave no range on the old side, and lose their edge spaces.
        self.assertEqual(sources.word_changes("\tif err != nil {", "\tif err != nil && ok {"),
                         ([], [[15, 20]]))
        # Lines with too little in common get no word ranges; indentation does not count.
        self.assertIsNone(sources.word_changes("        foo", "        bar"))
        self.assertIsNone(sources.word_changes("foo bar baz", "qux quux baz"))
        self.assertEqual(sources.side_by_side(["  int x = 1;"], ["  long x = 1;"]),
                         [[0, 0, 1, [[2, 5]], [[2, 6]]]])

    def test_for_view_reads_both_revisions(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*args):
                return subprocess.run(
                    ["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@example.com",
                     "-c", "commit.gpgsign=false", *args],
                    check=True, capture_output=True, text=True).stdout.strip()

            src = Path(d) / "a.java"
            git("init", "-q")
            src.write_text("class A {\n  void f() {\n    one();\n  }\n  void g() {}\n}\n")
            git("add", ".")
            git("commit", "-qm", "base")
            base_sha = git("rev-parse", "HEAD")
            src.write_text("class A {\n  // note\n  void f() {\n    two();\n  }\n  void g() {}\n"
                           "  void h() {}\n}\n")
            git("commit", "-qam", "head")
            head_sha = git("rev-parse", "HEAD")

            base = graph([("p.A.f()", 2, 4), ("p.A.g()", 5, 5)], [])
            head = graph([("p.A.f()", 3, 5), ("p.A.g()", 6, 6), ("p.A.h()", 7, 7)],
                         [("p.A.h()", "p.A.g()")])
            d_ = diff(base, head, *changed_lines(Path(d), base_sha, head_sha))
            view = slice_view(base, head, d_)
            code = sources.for_view(Path(d), base_sha, head_sha, base, head, view)

        self.assertEqual({fid: n.status for fid, n in view.nodes.items()},
                         {"p.A.f()": "modified", "p.A.h()": "added", "p.A.g()": "context"})
        self.assertEqual(code["p.A.f()"], {
            "old": {"file": "a.java", "start": 2, "lines": ["  void f() {", "    one();", "  }"]},
            "new": {"file": "a.java", "start": 3, "lines": ["  void f() {", "    two();", "  }"]},
            "rows": [[0, 0, 0], [1, 1, 1, [[4, 7]], [[4, 7]]], [2, 2, 0]]})
        self.assertEqual(code["p.A.h()"], {
            "old": None, "new": {"file": "a.java", "start": 7, "lines": ["  void h() {}"]},
            "rows": [[None, 0, 1]]})
        self.assertEqual(code["p.A.g()"],
                         {"new": {"file": "a.java", "start": 6, "lines": ["  void g() {}"]}})


class PublicChainTest(unittest.TestCase):
    def test_chains_stop_at_the_nearest_public_function(self):
        # api -> I.run ~> Impl.run -> helper -> changed; deep -> api is never drawn.
        fns = [("p.changed()", 1, 3), ("p.helper()", 4, 6), ("p.Impl.run()", 7, 9),
               ("p.api()", 10, 12), ("p.deep()", 13, 15), ("p.orphan()", 16, 18)]
        edges = [("p.helper()", "p.changed()"), ("p.Impl.run()", "p.helper()"),
                 ("p.api()", "p.I.run()"), ("p.deep()", "p.api()"),
                 ("p.orphan()", "p.changed()")]
        base = graph(fns, edges)
        head = graph(fns, edges)
        head.callees["p.I.run()"] = Function("p.I.run()", "pkg", "I.run()")
        head.overrides = {("p.I.run()", "p.Impl.run()")}
        for fid in ("p.api()", "p.deep()"):
            head.functions[fid] = Function(fid, "pkg", fid, "a.java", 1, 1, public=True)
        view = slice_view(base, head, diff(base, head, {}, {"a.java": {2}}), context_callers=0)
        before = set(view.nodes)

        self.assertEqual(add_public_chains(head, view), ["p.api()"])
        self.assertEqual(set(view.nodes) - before,
                         {"p.helper()", "p.Impl.run()", "p.I.run()", "p.api()"})
        self.assertTrue(all(view.nodes[f].chain for f in set(view.nodes) - before))
        self.assertTrue(view.nodes["p.api()"].public)
        chain = {(e.source, e.target): e.kind for e in view.edges if e.chain}
        self.assertEqual(chain, {("p.api()", "p.I.run()"): "context",
                                 ("p.I.run()", "p.Impl.run()"): "dispatch",
                                 ("p.Impl.run()", "p.helper()"): "context",
                                 ("p.helper()", "p.changed()"): "context"})
        self.assertNotIn("p.orphan()", view.nodes)


class TestFunctionsTest(unittest.TestCase):
    def setUp(self):
        # a, b, t1 and t2 call changed; api calls the test t1; api2 calls the changed test.
        fns = [("p.changed()", 1, 3), ("p.a()", 4, 5), ("p.b()", 6, 7), ("p.t1()", 8, 9),
               ("p.t2()", 10, 11), ("p.api()", 12, 13), ("p.tchanged()", 14, 16), ("p.api2()", 17, 18)]
        edges = [("p.a()", "p.changed()"), ("p.b()", "p.changed()"), ("p.t1()", "p.changed()"),
                 ("p.t2()", "p.changed()"), ("p.api()", "p.t1()"), ("p.api2()", "p.tchanged()")]
        self.base, self.head = graph(fns, edges), graph(fns, edges)
        for g in (self.base, self.head):
            for fid, fn in g.functions.items():
                g.functions[fid] = dataclasses.replace(
                    fn, test=fid in ("p.t1()", "p.t2()", "p.tchanged()"), public=fid in ("p.api()", "p.api2()"))
        self.d = diff(self.base, self.head, {}, {"a.java": {2, 15}})

    def test_tests_are_callers_of_their_own(self):
        view = slice_view(self.base, self.head, self.d, context_callers=1)
        self.assertEqual(set(view.nodes), {"p.changed()", "p.tchanged()", "p.a()", "p.t1()", "p.api2()"})
        self.assertEqual({f for f, n in view.nodes.items() if n.test}, {"p.tchanged()", "p.t1()"})

    def test_chains_neither_start_at_nor_pass_through_tests(self):
        view = slice_view(self.base, self.head, self.d, context_callers=0)
        self.assertEqual(add_public_chains(self.head, view), [])

    def test_quoted_titles_are_not_shortened(self):
        g = graph([('p.test("a title")', 1, 2), ('p.describe("A") > it("b")', 3, 4), ("p.f(int)", 5, 6)], [])
        labels = render.short_labels(slice_view(CallGraph(), g, diff(CallGraph(), g, {}, {})))
        self.assertEqual(sorted(labels.values()), ['describe("A") > it("b")', 'f(…)', 'test("a title")'])


class LinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, repo, *args):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True).stdout.strip()

    def test_heading(self):
        repo = self.dir / "r"
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "Add the thing\n\nBody.")
        head = self.git(repo, "rev-parse", "HEAD")
        self.assertEqual(links.heading(repo, "b" * 40, head, "o/r", None, None), {
            "title": "Add the thing", "pr": None, "url": f"https://github.com/o/r/compare/{'b' * 40}...{head}"})
        self.assertEqual(links.heading(repo, "b" * 40, head, None, 7, "Given"),
                         {"title": "Given", "pr": 7, "url": None})
        with mock.patch.object(links, "pr_title", return_value=None) as fetch:
            self.assertEqual(links.heading(repo, "b" * 40, head, "o/r", 7, None),
                             {"title": None, "pr": 7, "url": "https://github.com/o/r/pull/7"})
        fetch.assert_called_once_with("o/r", 7)

    def test_pr_title_without_gh(self):
        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return io.BytesIO(self.body)

            def __exit__(self, *exc):
                return False

        with mock.patch.object(pullrequest.shutil, "which", return_value=None), \
                mock.patch.object(pullrequest.urllib.request, "urlopen",
                                  return_value=Response(b'{"title": "Fix it"}')) as get:
            self.assertEqual(links.pr_title("o/r", 7), "Fix it")
        request = get.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/o/r/pulls/7")
        with mock.patch.object(pullrequest.shutil, "which", return_value=None), \
                mock.patch.object(pullrequest.urllib.request, "urlopen", side_effect=OSError("offline")):
            self.assertIsNone(links.pr_title("o/r", 7))

    def test_github_repo_from_remotes(self):
        main, wt = self.dir / "main", self.dir / "wt"
        for r in (main, wt):
            r.mkdir()
            self.git(r, "init", "-q")
        self.git(main, "remote", "add", "fork", "git@github.com:someone/sdk-go.git")
        self.git(main, "remote", "add", "origin", "https://github.com/temporalio/sdk-go.git")
        self.assertEqual(links.github_repo(main), "temporalio/sdk-go")
        # A worktree whose only remote is the main checkout.
        self.git(wt, "remote", "add", "local", str(main / ".git"))
        self.assertEqual(links.github_repo(wt), "temporalio/sdk-go")
        self.assertIsNone(links.github_repo(wt, follow_local=False))

    def test_anchors_shown_lines_and_zed_roots(self):
        repo = self.dir / "r"
        repo.mkdir()
        self.git(repo, "init", "-q")
        body = "".join(f"line {i}\n" for i in range(1, 21))
        (repo / "old.go").write_text(body)
        (repo / "same.go").write_text(body)
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "base")
        base = self.git(repo, "rev-parse", "HEAD")
        self.git(repo, "mv", "old.go", "new.go")
        (repo / "same.go").write_text(body.replace("line 10\n", "line ten\n"))
        self.git(repo, "commit", "-qam", "head")
        head = self.git(repo, "rev-parse", "HEAD")

        sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
        self.assertEqual(links.diff_anchors(repo, base, head),
                         {"old.go": sha("new.go"), "new.go": sha("new.go"), "same.go": sha("same.go")})

        got = links.for_viewer(repo, base, head, self.dir / "b", self.dir / "h", "o/r", 7)
        self.assertEqual(got["github"]["shown"], {"old": {"same.go": [[7, 13]]},
                                                  "new": {"same.go": [[7, 13]]}})
        self.assertEqual(got["zed"], {"old": str((self.dir / "b").resolve()),
                                      "new": str(repo.resolve())})
        self.git(repo, "checkout", "-q", base)
        got = links.for_viewer(repo, base, head, self.dir / "b", self.dir / "h", None, None)
        self.assertEqual(got["zed"]["new"], str((self.dir / "h").resolve()))
        self.assertIsNone(got["github"])



class PullRequestTest(unittest.TestCase):
    def test_parse_url(self):
        for url in ("https://github.com/o/r/pull/12", "github.com/o/r/pull/12/files",
                    "https://www.github.com/o/r/pull/12?w=1#diff-abc", " https://github.com/o/r/pull/12/ "):
            self.assertEqual(pullrequest.parse_url(url), ("o/r", 12), url)
        for text in ("https://github.com/o/r/issues/12", "https://github.com/o/r", "o/r#12",
                     "https://gitlab.com/o/r/pull/12"):
            self.assertIsNone(pullrequest.parse_url(text), text)

    def test_arguments(self):
        a = parse_args(["--pr", "https://github.com/o/r/pull/3"])
        self.assertEqual((a.pr, a.lang), (("o/r", 3), None))
        self.assertEqual(parse_args(["--lang", "go", "--pr", "3", "--base", "b", "--head", "h"]).pr, 3)
        with mock.patch("sys.stderr", io.StringIO()):
            for argv in (["--pr", "https://github.com/o/r/pull/3", "--head", "h"],
                         ["--pr", "3"],
                         ["--base", "b"],
                         ["--pr", "https://github.com/o/r/pull/3", "--github-repo", "x/y"],
                         ["--pr", "o/r#3", "--base", "b", "--head", "h"]):
                with self.assertRaises(SystemExit, msg=argv):
                    parse_args(["--lang", "go", *argv])

    def test_lookup_takes_the_merge_base(self):
        answers = {"repos/o/r/pulls/3": {"title": "T", "base": {"sha": "tip"}, "head": {"sha": "h"}},
                   "repos/o/r/compare/tip...h?per_page=1": {"merge_base_commit": {"sha": "mb"}}}
        with mock.patch.object(pullrequest, "api", side_effect=answers.__getitem__):
            self.assertEqual(pullrequest.lookup("o/r", 3), pullrequest.PullRequest("o/r", 3, "T", "mb", "h"))

    def test_checkout_prefers_a_local_repository(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            git = lambda *args: subprocess.run(
                ["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@example.com",
                 "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            git("commit", "-q", "--allow-empty", "-m", "head")
            head = git("rev-parse", "HEAD")
            pr = pullrequest.PullRequest("o/r", 3, None, base, head)
            self.assertEqual(pullrequest.checkout(pr, repo, Path(d) / "cache", print), repo)
            with self.assertRaisesRegex(pullrequest.PullRequestError, "lacks commit"):
                pullrequest.checkout(dataclasses.replace(pr, head="f" * 40), repo, Path(d) / "cache", print)



class LanguageChoiceTest(unittest.TestCase):
    def test_source_counts_skip_excluded_files(self):
        self.assertEqual(source_counts(["a.go", "a_test.go", "mocks/m.go", "src/x.rs", "README.md",
                                        "lib/c.ts", "lib/c.js", "temporalio/api/x.py"]),
                         {"go": 2, "rust": 1, "typescript": 1})

    def test_choose_language(self):
        with tempfile.TemporaryDirectory() as d:
            git = lambda *args: subprocess.run(
                ["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@example.com",
                 "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            commits = {}
            for name, files in (("tie", ["a.go", "b.rs"]), ("go", ["c.go", "d.md"])):
                for f in files:
                    (Path(d) / f).write_text("x\n")
                git("add", "-A")
                git("commit", "-q", "-m", name)
                commits[name] = git("rev-parse", "HEAD")
            with mock.patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(choose_language(Path(d), base, commits["go"]), "go")
                self.assertIn("also changed: rust (1)", err.getvalue())
                with self.assertRaisesRegex(SystemExit, "are go as rust"):
                    choose_language(Path(d), base, commits["tie"])
                with self.assertRaisesRegex(SystemExit, "none of the changed files"):
                    choose_language(Path(d), commits["tie"], commits["tie"])


class WalkthroughTest(unittest.TestCase):
    def test_kept_for_the_same_commits_and_moved_aside_for_others(self):
        with tempfile.TemporaryDirectory() as d:
            out, logged = Path(d), []
            walk = out / "walkthrough.js"
            walkthrough.prepare(out, None, ("b", "h1"), logged.append)
            self.assertEqual(walk.read_text(), walkthrough.STUB)
            self.assertIn("CGDIFF_WALKTHROUGH", (out / "AGENTS.md").read_text())

            (out / "diff.json").write_text(json.dumps({"meta": {"base": "b", "head": "h1"}}))
            self.assertEqual(walkthrough.commits(out), ("b", "h1"))
            walk.write_text("CGDIFF_WALKTHROUGH = [];")
            walkthrough.prepare(out, ("b", "h1"), ("b", "h1"), logged.append)
            self.assertEqual(walk.read_text(), "CGDIFF_WALKTHROUGH = [];")

            walkthrough.prepare(out, ("b", "h1"), ("b", "h2"), logged.append)
            self.assertEqual(walk.read_text(), walkthrough.STUB)
            self.assertEqual((out / "walkthrough-h1.js").read_text(), "CGDIFF_WALKTHROUGH = [];")
            self.assertEqual(len(logged), 1)


if __name__ == "__main__":
    unittest.main()
