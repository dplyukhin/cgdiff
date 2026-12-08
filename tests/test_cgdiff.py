import json
import re
import tempfile
import unittest
from pathlib import Path

from cgdiff import render
from cgdiff.extract import ExtractionError, check_coverage, excluder, load
from cgdiff.graphdiff import diff, parse_hunks, slice_view
from cgdiff.languages import BLANK_PREFIX, LANGUAGES, prepare_go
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
        }
        g = load(tables, excluder([r"/src/test/", r"^src/test/"]))
        self.assertEqual(set(g.functions), {"p.A.run()"})
        self.assertEqual(g.edges, {
            ("p.A.run()", "p.I.go()"): ["src/main/A.java:2", "src/main/A.java:3"],
            ("p.A.run()", "java.lang.String.trim()"): ["src/main/A.java:4"],
        })
        self.assertTrue(g.callees["p.I.go()"].in_repo)
        self.assertFalse(g.callees["java.lang.String.trim()"].in_repo)


class CoverageTest(unittest.TestCase):
    def test_low_coverage_fails(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)
            for name in ("a.go", "b.go", "c_test.go"):
                (src / name).write_text("package p\n")
            go = LANGUAGES["go"]
            excluded = excluder(go.exclude)
            self.assertEqual(check_coverage(go, src, {"a.go", "b.go"}, excluded), 1.0)
            with self.assertRaisesRegex(ExtractionError, "extracted 50% .* b.go"):
                check_coverage(go, src, {"a.go"}, excluded)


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

    def test_mermaid(self):
        text = render.mermaid(self.view)
        self.assertNotRegex(text, r"\[\"[^\"]*<")
        self.assertIn('["A.f(…) [signature]"]:::modified', text)
        self.assertRegex(text, r"n\d ==> n\d")
        self.assertIn("linkStyle 0 stroke:#2b8a3e", text)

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


if __name__ == "__main__":
    unittest.main()
