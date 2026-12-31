"""Tests use only synthetic records. Engine observations are pinned to the tested versions."""

import contextlib
import csv
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

import csv_witness as w
from witness_report import render

TESTED = {"1.4.5", "1.5.6", "2.0.1"}


class ReferenceTests(unittest.TestCase):
    def test_multiline_and_bom(self):
        data = '\ufeffname,note\r\nفارس,"two\r\nlines"\r\nsun,"""quoted"""\r\n'.encode()
        ref = w.parse_reference(data, "comma", True)
        self.assertEqual(ref.header, ("name", "note"))
        self.assertEqual(ref.rows, [("فارس", "two\r\nlines"), ("sun", '"quoted"')])
        self.assertEqual(ref.spans, [(2, 3), (4, 4)])
        self.assertEqual(ref.physical_lines, 4)

    def test_no_header_and_blank_records(self):
        ref = w.parse_reference(b"hello\n\nworld\n", "comma", False)
        self.assertIsNone(ref.header)
        self.assertEqual(ref.rows, [("hello",), ("",), ("world",)])
        self.assertEqual(ref.blanks, 1)

    def test_ragged_examples_point_to_physical_lines(self):
        data = b'one,two\n1,"a\nb"\n2,ab,c\n3\n'
        summary = w.parse_reference(data, "comma", True).summary(1)
        self.assertEqual(summary["irregular"], 2)
        self.assertEqual(summary["irregular_examples"], [{"lines": [4, 4], "width": 3}])

    def test_invalid_csv_is_never_guessed(self):
        for data in [
            b"",
            b"onlyheader",
            b"a\n\xff\n",
            b"a\n\x00\n",
            b'a\n"missing\n',
            b'x\n"bad"x\n',
        ]:
            with self.subTest(data=data), self.assertRaises(w.AuditError):
                w.audit(data)

    def test_reject_limits(self):
        for name, value in [
            ("MAX_BYTES", 3),
            ("MAX_FIELDS", 3),
            ("MAX_COLUMNS", 1),
            ("MAX_RECORDS", 1),
        ]:
            with (
                self.subTest(name=name),
                patch.object(w, name, value),
                self.assertRaises(w.AuditError),
            ):
                w.audit(b"a,b\n1,2\n3,4\n")

    def test_reject_invalid_arguments(self):
        for kw in [
            {"delimiter": "▸"},
            {"key": 2},
            {"key": True},
            {"limit": 0},
            {"limit": 101},
            {"header": "yes"},
        ]:
            with self.subTest(kw=kw), self.assertRaises(w.AuditError):
                w.audit(w.DEMO, **kw)


class ComparisonTests(unittest.TestCase):
    def test_duplicate_deficit_is_ambiguous(self):
        ref = w.parse_reference(b"h\nx\ny\nx\nx\n", "comma", True)
        p = w.compare(ref, [("y",), ("x",), ("x",)], ("h",))
        self.assertEqual(
            p["examples"],
            [
                {
                    "unmatched": 1,
                    "source_copies": 3,
                    "result_copies": 2,
                    "candidate_lines": [[2, 2], [4, 4], [5, 5]],
                }
            ],
        )
        self.assertEqual(p["unmatched_source"], 1)
        self.assertEqual(p["unmatched_result"], 0)

    def test_duplicate_and_group_example_limits(self):
        ref = w.parse_reference(b"h\nx\ny\nx\nx\n", "comma", True)
        p = w.compare(ref, [], ("h",), limit=1)
        self.assertEqual(p["unmatched_groups"], 2)
        self.assertEqual(p["examples"][0]["candidate_lines"], [[2, 2]])
        self.assertEqual(p["examples"][0]["source_copies"], 3)

    def test_same_multiset_wrong_order(self):
        ref = w.parse_reference(b"h\nx\ny\nx\n", "comma", True)
        p = w.compare(ref, [("x",), ("x",), ("y",)], ("h",))
        self.assertTrue(p["order_only"])
        self.assertEqual(p["first_divergence"], 2)
        self.assertEqual(p["state"], "different")

    def test_header_only(self):
        ref = w.parse_reference(b"A,B\nx,y\n", "comma", True)
        p = w.compare(ref, ref.rows, ("A", "B_1"))
        self.assertFalse(p["header_equal"])
        self.assertIsNone(p["first_divergence"])
        self.assertEqual(p["state"], "different")
        self.assertEqual(w.compare(ref, ref.rows, ("f1", "f2"), positional=True)["state"], "match")

    def test_key_alignment_handles_changes_additions_and_drops(self):
        ref = w.parse_reference(b'a,b\nx,y\nq,"long\nvalue"\nz,b', "comma", True)
        p = w.compare(ref, [("z", "b"), ("q", "new"), ("new", "item")], ("a", "b"), key=1)
        k = p["key"]
        self.assertEqual((k["changed"], k["missing"], k["added"]), (1, 1, 1))
        self.assertEqual(
            k["examples"][1], {"kind": "changed", "lines": [3, 4], "columns": [2], "result_row": 2}
        )

    def test_key_not_guessed_across_duplicates_or_empty_cells(self):
        ref = w.parse_reference(b"x,y\na,b\na,c\n", "comma", True)
        self.assertEqual(w.key_compare(ref, ref.rows, 1, 5)["state"], "nonunique-or-empty-source")
        for row in [("y", None), ("y", ""), ("x",), ("y", "b")]:
            self.assertEqual(
                w.key_compare(ref, [("x", "b"), row], 2, 5)["state"], "nonunique-or-empty-result"
            )

    def test_randomized_multisets_against_removal_oracle(self):
        rng = random.Random(505)
        for _ in range(250):
            data = [rng.choice("abcd") for i in range(rng.randint(1, 30))]
            ref = w.parse_reference(("\n".join(data) + "\n").encode(), "comma", False)
            observed = [(rng.choice("abcde"),) for i in range(rng.randrange(40))]
            missing = list(ref.rows)
            extra = 0
            for row in observed:
                if row in missing:
                    missing.remove(row)
                else:
                    extra += 1
            p = w.compare(ref, observed, ("col",))
            self.assertEqual((p["unmatched_source"], p["unmatched_result"]), (len(missing), extra))
            self.assertEqual(p["state"] == "match", observed == ref.rows)


class RealDatabaseTests(unittest.TestCase):
    def test_clean_text(self):
        report = w.audit(b"id,team\n1,abc\n2,def\n")
        self.assertTrue(all(p["state"] == "match" for p in report["probes"].values()))

    def test_single_column_silent_loss(self):
        report = w.audit(w.DEMO)
        self.assertEqual(report["probes"]["explicit"]["state"], "match")
        if duckdb.__version__ in TESTED:
            self.assertEqual(report["sniff"]["default"]["skip"], 2)
            for name in ["inferred", "text", "full"]:
                p = report["probes"][name]
                self.assertEqual((p["rows"], p["columns"], p["unmatched_source"]), (0, 2, 2))

    def test_late_quote_and_sample_size(self):
        data = b"n,p\n" + b"x,y\n" * 21000 + b'a,"hello,world"\n'
        report = w.audit(data)
        self.assertEqual(report["probes"]["explicit"]["rows"], 21001)
        if duckdb.__version__ in TESTED:
            self.assertEqual(report["probes"]["text"]["state"], "error")
            self.assertEqual(report["probes"]["full"]["state"], "match")

    def test_materialization_reveals_decimal_formatting(self):
        report = w.audit(b"item,price\ntea,1.00\npie,2.30\n", key=1)
        self.assertEqual(report["probes"]["text"]["state"], "match")
        if duckdb.__version__ in TESTED:
            p = report["probes"]["inferred"]
            self.assertEqual(p["key"]["changed"], 2)
            self.assertEqual(p["key"]["examples"][0]["columns"], [2])

    def test_no_header_does_not_promote_a_record(self):
        report = w.audit(b"alpha,bravo\ncharlie,delta\n", header=False)
        self.assertEqual(report["probes"]["explicit"]["rows"], 2)
        self.assertIn("header=false", report["verified_sql"])

    def test_empty_text_is_distinct_from_null(self):
        report = w.audit(b"id,note\n1,\n2,word\n", key=1)
        self.assertEqual(report["probes"]["text"]["null_cells"], 1)
        self.assertEqual(report["probes"]["explicit"]["null_cells"], 0)
        self.assertEqual(report["probes"]["explicit"]["state"], "match")

    def test_ragged_reference_withholds_sql(self):
        report = w.audit(b"id,role\na,dev\nb,owner,x\nc,test,y\n")
        self.assertIsNone(report["verified_sql"])
        self.assertEqual(report["probes"]["explicit"]["state"], "not-run")

    def test_duplicates_in_header_are_reported(self):
        report = w.audit(b"x,x\n1,2\n3,4\n")
        self.assertFalse(report["probes"]["text"]["header_equal"])
        self.assertIsNone(report["probes"]["explicit"]["header_equal"])

    def test_verified_sql_replays_outside_auditor(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input's file.csv"
            for name, delim in w.DELIMITERS.items():
                f = io.StringIO(newline="")
                writer = csv.writer(f, delimiter=delim)
                rows = [
                    ["100", f"north{delim}south"],
                    ["200", 'quote "ok"'],
                    ["300", ""],
                    ["400", "مرحبا"],
                    ["500", "a\r\nb"],
                ]
                writer.writerows([["identifier", "value"], *rows])
                buf = f.getvalue().encode("utf-8-sig")
                path.write_bytes(buf)
                result = w.audit(buf, delimiter=name)
                self.assertIsNotNone(result["verified_sql"], name)
                self.assertNotIn("identifier", result["verified_sql"])
                with duckdb.connect() as c:
                    values = c.execute(result["verified_sql"], [str(path)]).fetchall()
                self.assertEqual(values, [tuple(r) for r in rows])

    def test_reports_omit_content_and_file_names(self):
        data = b"secret-header,other\nsecret-marker,1.00\nsecret-item,2.50\n"
        report = w.audit(data, key=1)
        for result in [w.describe(report), json.dumps(report), render(report)]:
            self.assertNotIn("secret-", result)
            self.assertNotIn("source.csv", result)
        self.assertNotIn("<script", render(report).lower())

    def test_html_nonmatch_is_escaped(self):
        report = w.audit(w.DEMO)
        report["duckdb"] = "<b>Hello</b>"
        report["probes"]["inferred"] = {"state": "error", "reason": "<script>oops"}
        html = render(report)
        self.assertIn("&lt;b&gt;Hello", html)
        self.assertNotIn("<script>", html)


class CommandTests(unittest.TestCase):
    def call(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = w.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_json_and_required_probe(self):
        code, output, _ = self.call("--demo", "--json", "--require", "explicit")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["format"], 1)
        if duckdb.__version__ in TESTED:
            self.assertEqual(self.call("--demo")[0], 1)

    def test_literal_path_and_html_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "[test].csv"
            path.write_bytes(w.DEMO)
            out = Path(folder) / "report.html"
            args = [str(path), "--html", str(out), "--require", "explicit"]
            self.assertEqual(self.call(*args)[0], 0)
            before = out.read_bytes()
            self.assertEqual(self.call(*args)[0], 2)
            self.assertEqual(out.read_bytes(), before)
            self.assertEqual(path.read_bytes(), w.DEMO)

    def test_sql_stdout_clean_or_empty(self):
        code, output, err = self.call("--demo", "--sql")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(output.startswith("SELECT"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shape.csv"
            path.write_bytes(b"head\nx,y\n")
            status, output, err = self.call(str(path), "--sql")
            self.assertEqual((status, output), (1, ""))
            self.assertIn("No verified", err)

    def test_invalid_file_has_no_raw_diagnostic(self):
        code, out, err = self.call("does-not-exist-private.csv")
        self.assertEqual((code, out), (2, ""))
        self.assertNotIn("private", err)


if __name__ == "__main__":
    unittest.main()
