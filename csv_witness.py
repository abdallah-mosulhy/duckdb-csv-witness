"""Compare a local CSV with what DuckDB materializes. Cell values stay out of reports."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import duckdb

MAX_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 100_000
MAX_FIELDS = 1_000_000
MAX_COLUMNS = 512
DELIMITERS = {"comma": ",", "tab": "\t", "pipe": "|", "semicolon": ";"}
MODES = ("inferred", "text", "full", "explicit")
DEMO = b"action\nlogin\nstay;late\n"
Row = tuple[str | None, ...]
Span = tuple[int, int]


class AuditError(ValueError):
    """Safe to display. Never include source data or database exception messages."""


@dataclass
class Reference:
    rows: list[Row]
    spans: list[Span]
    width: int
    header: Row | None
    physical_lines: int
    blanks: int

    def summary(self, limit):
        bad = [i for i, row in enumerate(self.rows) if len(row) != self.width]
        return {
            "records": len(self.rows),
            "columns": self.width,
            "header": self.header is not None,
            "lines": self.physical_lines,
            "blank_records": self.blanks,
            "irregular": len(bad),
            "irregular_examples": [
                {"lines": list(self.spans[i]), "width": len(self.rows[i])} for i in bad[:limit]
            ],
        }


def parse_reference(data: bytes, delimiter: str, header: bool) -> Reference:
    if delimiter not in DELIMITERS:
        raise AuditError("Choose comma, tab, semicolon or pipe.")
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise AuditError("Provide up to 16 MiB of CSV bytes.")
    if b"\x00" in data:
        raise AuditError("Binary input or NUL byte. Use UTF-8 CSV.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AuditError("CSV must be UTF-8.") from None
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=DELIMITERS[delimiter], strict=True)
    rows = []
    spans = []
    fields = blanks = 0
    try:
        while True:
            first = reader.line_num + 1
            record = next(reader, None)
            if record is None:
                break
            if not record:
                blanks += 1
                record = [""]
            fields += len(record)
            if (
                len(record) > MAX_COLUMNS
                or fields > MAX_FIELDS
                or len(rows) >= MAX_RECORDS + int(header)
            ):
                raise AuditError(
                    "Limit of 512 columns, 1,000,000 fields or 100,000 records exceeded."
                )
            rows.append(tuple(record))
            spans.append((first, reader.line_num))
    except csv.Error:
        raise AuditError(f"CSV syntax or field size error near line {reader.line_num}.") from None
    if len(rows) <= int(header):
        raise AuditError("No data records. Check the header option.")
    width = len(rows[0])
    names = rows.pop(0) if header else None
    if header:
        spans.pop(0)
    return Reference(rows, spans, width, names, reader.line_num, blanks)


def key_compare(ref, output, key, limit):
    """Compare individual fields only when a user-selected positional key is unique."""

    def index(rows):
        found = {}
        for i, row in enumerate(rows):
            if len(row) < key or row[key - 1] in (None, "") or row[key - 1] in found:
                return None
            found[row[key - 1]] = i
        return found

    left = index(ref.rows)
    if left is None:
        return {"state": "nonunique-or-empty-source", "column": key}
    right = index(output)
    if right is None:
        return {"state": "nonunique-or-empty-result", "column": key}
    missing = added = changed = 0
    examples = []
    for identifier, i in left.items():
        if identifier not in right:
            missing += 1
            if len(examples) < limit:
                examples.append({"lines": list(ref.spans[i]), "kind": "absent-key"})
            continue
        j = right[identifier]
        a, b = ref.rows[i], output[j]
        if a != b:
            changed += 1
            if len(examples) < limit:
                different = [
                    k + 1
                    for k in range(max(len(a), len(b)))
                    if k >= min(len(a), len(b)) or a[k] != b[k]
                ]
                examples.append(
                    {
                        "lines": list(ref.spans[i]),
                        "kind": "changed",
                        "result_row": j + 1,
                        "columns": different,
                    }
                )
    added = len(right) - len(left) + missing
    return {
        "state": "compared",
        "column": key,
        "missing": missing,
        "added": added,
        "changed": changed,
        "examples": examples,
    }


def compare(ref: Reference, output: list[Row], names: Row, *, positional=False, key=None, limit=5):
    """Exact frequency comparison. Do not assign an unmatched copy to an arbitrary line."""
    source = Counter(ref.rows)
    imported = Counter(output)
    deficits = source - imported
    extras = imported - source
    examples = {}
    for i, row in enumerate(ref.rows):
        if row not in deficits:
            continue
        if row not in examples and len(examples) < limit:
            examples[row] = {
                "unmatched": deficits[row],
                "source_copies": source[row],
                "result_copies": imported[row],
                "candidate_lines": [],
            }
        if row in examples and len(examples[row]["candidate_lines"]) < limit:
            examples[row]["candidate_lines"].append(list(ref.spans[i]))
    prefix = 0
    while prefix < min(len(output), len(ref.rows)) and ref.rows[prefix] == output[prefix]:
        prefix += 1
    ordered = prefix == len(output) == len(ref.rows)
    header_ok = None if positional or ref.header is None else ref.header == names
    changed = header_ok is False or len(names) != ref.width or not ordered
    result = {
        "state": "different" if changed else "match",
        "rows": len(output),
        "columns": len(names),
        "header_equal": header_ok,
        "unmatched_source": sum(deficits.values()),
        "unmatched_result": sum(extras.values()),
        "order_only": not ordered and not deficits and not extras,
        "first_divergence": None if ordered else prefix + 1,
        "examples": list(examples.values()),
        "unmatched_groups": len(deficits),
        "null_cells": sum(row.count(None) for row in output),
    }
    if key is not None:
        result["key"] = key_compare(ref, output, key, limit)
    return result


def explicit_sql(width, delimiter, header):
    """Return positional names, no paths or input identifiers. Bind one filename."""
    if not isinstance(width, int) or not 1 <= width <= MAX_COLUMNS or delimiter not in DELIMITERS:
        raise AuditError("Unsupported schema.")
    keys = [f"'f{i + 1}'" for i in range(width)]
    columns = ", ".join(k + ": 'VARCHAR'" for k in keys)
    return (
        "SELECT * FROM read_csv(\n  ?, auto_detect=false, parallel=false,\n"
        + f"  header={'true' if header else 'false'}, delim='{DELIMITERS[delimiter]}', "
        + "quote='\"', escape='\"',\n"
        + "  columns={"
        + columns
        + "},\n"
        + "  force_not_null=["
        + ", ".join(keys)
        + "]\n)"
    )


def _sniff(con, path, full):
    try:
        row = con.execute(
            "SELECT Delimiter, SkipRows, HasHeader FROM sniff_csv(?"
            + (", sample_size=-1" if full else "")
            + ")",
            [path],
        ).fetchone()
        return {
            "delimiter": next((k for k, v in DELIMITERS.items() if row[0] == v), "other"),
            "skip": row[1],
            "header": row[2],
        }
    except duckdb.Error:
        return None


def _materialize(con, path, query):
    # Materialization is deliberate. A cast in the scan projection may be
    # pushed down, hiding a conversion that would occur when loading a table.
    con.execute("CREATE OR REPLACE TEMP TABLE witnessed AS " + query, [path])
    cursor = con.execute("SELECT CAST(COLUMNS(*) AS VARCHAR) FROM witnessed")
    columns = tuple(col[0] for col in cursor.description)
    if len(columns) > MAX_COLUMNS:
        raise AuditError("Output column limit.")
    output = []
    while batch := cursor.fetchmany(1024):
        output.extend(batch)
        if len(output) > MAX_RECORDS + 1 or len(columns) * len(output) > MAX_FIELDS + MAX_COLUMNS:
            raise AuditError("Output size limit.")
    return columns, output


def audit(data: bytes, *, delimiter="comma", header=True, key=None, limit=5):
    if type(header) is not bool or type(limit) is not int or not 1 <= limit <= 100:
        raise AuditError("Use a boolean header and 1–100 examples.")
    ref = parse_reference(data, delimiter, header)
    if key is not None and (type(key) is not int or not 1 <= key <= ref.width):
        raise AuditError("Key must be a one-based column index in the input.")
    summary = ref.summary(limit)
    report = {
        "format": 1,
        "duckdb": duckdb.__version__,
        "source": summary,
        "delimiter": delimiter,
        "probes": {},
        "verified_sql": None,
    }
    queries = {
        "inferred": "SELECT * FROM read_csv(?, parallel=false)",
        "text": "SELECT * FROM read_csv(?, parallel=false, all_varchar=true)",
        "full": "SELECT * FROM read_csv(?, parallel=false, all_varchar=true, sample_size=-1)",
        "explicit": explicit_sql(ref.width, delimiter, header),
    }
    # A single literal snapshot prevents path expansion by DuckDB and keeps
    # each probe on exactly the same bytes, even if the input changes.
    with tempfile.TemporaryDirectory(prefix="csv-witness-") as temp:
        path = Path(temp) / "source.csv"
        path.write_bytes(data)
        con = duckdb.connect(
            ":memory:",
            config={
                "threads": "1",
                "memory_limit": "384MB",
                "autoinstall_known_extensions": "false",
                "autoload_known_extensions": "false",
                "temp_directory": temp,
            },
        )
        try:
            report["sniff"] = {
                "default": _sniff(con, str(path), False),
                "full": _sniff(con, str(path), True),
            }
            for mode, sql in queries.items():
                if mode == "explicit" and summary["irregular"]:
                    report["probes"][mode] = {"state": "not-run", "reason": "irregular-width"}
                    continue
                try:
                    names, rows = _materialize(con, str(path), sql)
                except (duckdb.Error, AuditError) as exc:
                    report["probes"][mode] = {"state": "error", "reason": type(exc).__name__}
                    continue
                check = compare(
                    ref, rows, names, positional=mode == "explicit", key=key, limit=limit
                )
                report["probes"][mode] = check
                if mode == "explicit" and check["state"] == "match":
                    report["verified_sql"] = sql
                del rows
        finally:
            con.close()
    report["finding"] = finding(report)
    return report


def finding(report):
    probes = report["probes"]
    passed = {mode for mode, r in probes.items() if r["state"] == "match"}
    if report["source"]["irregular"]:
        return "The declared parser found different row widths. Inspect those lines before choosing a schema."
    if len(passed) == len(MODES):
        return "All four reads preserve the declared data. Keep this check when changing the file or engine."
    if "inferred" in passed:
        return "The inferred read matches. Check the other probes before changing import settings."
    if "text" in passed:
        return "The text-only read matches. Check inferred conversions before relying on the typed table."
    if "full" in passed:
        return "Sampling all records with text columns worked where default sampling did not."
    if "explicit" in passed:
        return "Only the explicit text schema matches. Check the guessed delimiter, header, skipped prefix and empty fields."
    return (
        "No read matched the declared records. Recheck your dialect and inspect the source lines."
    )


def describe(report):
    source = report["source"]
    lines = [
        f"DuckDB {report['duckdb']} | data records={source['records']}, columns={source['columns']}, physical lines={source['lines']}",
        f"Declared {report['delimiter']}, header={source['header']}, irregular widths={source['irregular']}",
    ]
    for label, meta in report["sniff"].items():
        if meta:
            lines.append(
                f"sniff_csv {label}: {meta['delimiter']}, skip={meta['skip']}, header={meta['header']}"
            )
    for label, probe in report["probes"].items():
        head = f"{label:9} {probe['state']:9}"
        if "reason" in probe:
            lines.append(head + " " + probe["reason"])
            continue
        lines.append(
            head
            + f" rows={probe['rows']}, cols={probe['columns']}, unmatched source/result {probe['unmatched_source']}/{probe['unmatched_result']}, NULLs {probe['null_cells']}"
        )
        if probe["header_equal"] is False:
            lines.append("  Column names differ.")
        if probe["order_only"]:
            lines.append("  Same record counts by value, different order.")
        if probe["first_divergence"] is not None:
            lines.append(f"  First different data position: {probe['first_divergence']}")
        for ex in probe["examples"]:
            spans = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in ex["candidate_lines"])
            more = " ..." if len(ex["candidate_lines"]) < ex["source_copies"] else ""
            lines.append(
                f"  Unmatched record at line range {spans}."
                if ex["source_copies"] == 1
                else f"  {ex['unmatched']} of {ex['source_copies']} copies unmatched. Candidate lines: {spans}{more}"
            )
        if probe["unmatched_groups"] > len(probe["examples"]):
            lines.append("  Further unmatched groups omitted.")
        if "key" in probe:
            k = probe["key"]
            if k["state"] == "compared":
                lines.append(
                    f"  By key {k['column']}: {k['changed']} changed, {k['missing']} absent, {k['added']} new."
                )
                for ex in k["examples"]:
                    lines.append(
                        f"    Lines {ex['lines'][0]}-{ex['lines'][1]}: {ex['kind']}"
                        + (f" columns {ex['columns']}" if "columns" in ex else "")
                    )
            else:
                lines.append("  Key comparison unavailable: " + k["state"])
    lines.append(report["finding"])
    if report["verified_sql"]:
        lines.append("Explicit all-text recipe verified on these bytes. Use --sql to print it.")
    return "\n".join(lines)


def read_local(path):
    if not path.is_file():
        raise AuditError("Expected a local regular file.")
    with path.open("rb") as src:
        return src.read(MAX_BYTES + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="?", type=Path)
    parser.add_argument("--demo", action="store_true", help="Try an embedded one-column fixture")
    parser.add_argument("--delimiter", choices=DELIMITERS, default="comma")
    parser.add_argument("--no-header", action="store_true")
    parser.add_argument("--key", type=int, help="Also compare by a unique one-based key column")
    parser.add_argument("--limit", type=int, default=5, help="Limit evidence per probe (1–100)")
    parser.add_argument(
        "--require", choices=MODES, default="inferred", help="Which probe must match for exit 0"
    )
    out = parser.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true")
    out.add_argument("--sql", action="store_true", help="Print a verified positional query only")
    out.add_argument("--html", type=Path, help="Save a standalone report in a new file")
    args = parser.parse_args(argv)
    if args.demo == (args.csv is not None):
        parser.error("Choose either a CSV or --demo.")
    if args.html and args.html.suffix.lower() not in (".html", ".htm"):
        parser.error("Use .html or .htm for the report.")
    try:
        data = DEMO if args.demo else read_local(args.csv)
        report = audit(
            data,
            delimiter=args.delimiter,
            header=not args.no_header,
            key=args.key,
            limit=args.limit,
        )
        if args.sql:
            if not report["verified_sql"]:
                print(
                    "No verified positional query. Run without --sql for details.", file=sys.stderr
                )
                return 1
            print(report["verified_sql"])
            return 0
        if args.html:
            from witness_report import render

            with args.html.open("x", encoding="utf-8", newline="\n") as destination:
                destination.write(render(report))
        print(json.dumps(report, indent=2) if args.json else describe(report))
        return 0 if report["probes"][args.require]["state"] == "match" else 1
    except AuditError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, duckdb.Error) as exc:
        print(
            type(exc).__name__ + ". Check local files, write permissions and engine setup.",
            file=sys.stderr,
        )
    return 2


if __name__ == "__main__":
    sys.exit(main())
