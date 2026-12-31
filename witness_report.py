"""Render self-contained, script-free HTML, with no CSV or paths in local reports."""

from html import escape

STYLE = """
*{box-sizing:border-box}
:root{font:16px/1.55 system-ui,sans-serif;background:#faf9f6;color:#1f343c;--teal:#005e58;--muted:#52666a;--edge:#d8dfdc;--rust:#973914}
body,p,h1,h2,h3,pre,figure{margin:0}
main,header{max-width:1090px;margin:auto;padding:0 34px}
header,.bar,.meta,.inputs,.badge,.legend{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header,.bar{justify-content:space-between}
header{padding-block:21px;border-bottom:1px solid var(--edge)}
header strong{font-size:21px;letter-spacing:-.6px}
.logo{display:inline-block;width:29px;height:27px;vertical-align:-6px;background:repeating-linear-gradient(0deg,#005e58 0 6px,transparent 6px 10px);margin-right:11px}
a{color:var(--teal);font-weight:660;text-underline-offset:4px}
h1{font:700 clamp(34px,4.1vw,52px)/1.12 Georgia,serif;letter-spacing:-.042em;margin:32px 0 14px}
h2{font-size:22px;line-height:1.25;letter-spacing:-.6px;margin-bottom:10px}
h3{font-size:17px;margin:0 0 7px}
.lead{max-width:800px;font-size:18px;color:var(--muted);margin:0 0 24px}
nav{display:flex;gap:9px;flex-wrap:wrap;margin:20px 0}
nav a{font-size:15px;padding:8px 15px;background:white;text-decoration:none;border:1px solid var(--edge);border-radius:8px}
nav a[aria-current],nav a:hover{color:white;background:var(--teal);border-color:var(--teal)}
:focus-visible{outline:3px solid #bc4c18;outline-offset:4px}
.panel,details{padding:20px 23px;margin:15px 0;background:white;border:1px solid var(--edge);border-radius:13px;min-width:0;overflow-wrap:anywhere}
.inputs{align-items:stretch;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.6fr)}
.inputs .panel{margin:0}
.fixture{background:#162f38;color:#eef9f3;border:none}
code,pre{font:14px/1.6 ui-monospace,"Cascadia Code",Consolas,monospace}
pre{overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.fixture pre{font-size:16px}
.tag{letter-spacing:.11em;font-weight:750;font-size:12px;color:var(--teal);margin:0 0 10px}
.fixture .tag{color:#91ded3}
.meta{font-size:15px;font-weight:650;gap:5px 18px}
small,.muted,summary,.legend{font-size:14px;color:var(--muted)}
.muted{margin:9px 0 0}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:13px 9px;border-bottom:1px solid var(--edge);white-space:nowrap}
th{font-size:13px;color:var(--muted)}
td:first-child,th:first-child{text-align:left;padding-left:0}
td:first-child{font-weight:670}
td:last-child,th:last-child{padding-right:0}
.table{overflow-x:auto}
.state{color:var(--rust);font-weight:720;padding:4px 9px;border-radius:6px;background:#fff1e9;font-size:14px}
.match{background:#dbf5eb;color:#00594a}
.error,.not-run{background:#eeeef4;color:#4a495d}
.bar small,.legend{margin-bottom:10px}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(390px,100%),1fr));gap:12px}
.pair details{margin:0}
summary{cursor:pointer;font-size:16px;font-weight:700;color:var(--teal)}
ul{padding-left:22px;margin-bottom:0;font-size:15px}
li{margin-bottom:4px}
.recipe{border-top:4px solid var(--teal)}
.recipe pre{background:#f2f6f4;padding:16px;border-radius:7px;margin-top:12px}
footer{padding:20px 0 44px;font-size:14px;color:var(--muted)}
@media(max-width:680px){main,header{padding-inline:15px}.inputs{grid-template-columns:minmax(0,1fr)}.panel,details{padding:15px}.lead{font-size:16px}nav a{font-size:14px;padding:8px 11px}header strong{font-size:18px}.table td,.table th{padding-inline:6px}.table{font-size:14px}td small{display:block}}
@media print{nav{display:none}.panel,details{break-inside:avoid}body{background:white}.table{overflow:visible}th,td{font-size:11px}}
"""

TITLES = {
    "inferred": "Inferred types",
    "text": "Text only",
    "full": "Text · full sample",
    "explicit": "Explicit schema",
}


def _h(v):
    return escape(str(v))


def _span(lines):
    return str(lines[0]) if lines[0] == lines[1] else str(lines[0]) + "–" + str(lines[1])


def _evidence(probe):
    facts = []
    if "reason" in probe:
        facts.append("Probe did not complete. " + probe["reason"])
    if probe.get("header_equal") is False:
        facts.append("Column names differ from the declared header.")
    if probe.get("order_only"):
        facts.append("The same values occur equally often in a different order.")
    if probe.get("first_divergence") is not None:
        facts.append(
            "First different data position, counting from 1 — "
            + str(probe["first_divergence"])
            + "."
        )
    for ex in probe.get("examples", []):
        spans = ", ".join(_span(s) for s in ex["candidate_lines"])
        if len(ex["candidate_lines"]) < ex["source_copies"]:
            spans += ", …"
        facts.append(
            ("Unmatched record at " + ("line " if "–" not in spans else "lines ") + spans + ".")
            if ex["source_copies"] == 1
            else f"{ex['unmatched']} of {ex['source_copies']} copies unmatched. Candidate lines {spans}."
        )
    if probe.get("unmatched_groups", 0) > len(probe.get("examples", [])):
        facts.append("More groups omitted. Raise --limit to include more examples.")
    if k := probe.get("key"):
        if k["state"] == "compared":
            facts.append(
                f"By key in column {k['column']} — {k['changed']} changed, {k['missing']} missing, {k['added']} new."
            )
            for item in k["examples"]:
                msg = "Lines " + _span(item["lines"]) + " — "
                if item["kind"] == "changed":
                    msg += "changed columns " + ", ".join(map(str, item["columns"]))
                else:
                    msg += "no matching key"
                facts.append(msg + ".")
        else:
            facts.append("No key comparison. " + k["state"])
    return "".join("<li>" + _h(f) + "</li>" for f in facts)


def _summary(report):
    src = report["source"]
    rows = []
    for name, probe in report["probes"].items():
        values = [
            probe.get(key, "—")
            for key in ("rows", "columns", "unmatched_source", "unmatched_result", "null_cells")
        ]
        fields = "".join("<td>" + _h(n) + "</td>" for n in values)
        state = _h(probe["state"])
        rows.append(
            f'<tr><td>{TITLES[name]}</td>{fields}<td><span class="state {state}">{state}</span></td></tr>'
        )
    return f"""
    <section class="panel">
    <div class="bar"><h2>What DuckDB returned</h2><small>Expected {src["records"]} {"row" if src["records"] == 1 else "rows"} × {src["columns"]} {"column" if src["columns"] == 1 else "columns"}</small></div>
    <div class="table" tabindex="0" role="region" aria-label="Probe totals">
    <table>
    <thead><tr><th>Probe</th><th>Rows</th><th>Columns</th><th>Source only</th><th>Result only</th><th>NULLs</th><th>Verdict</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></div>
    <p style="margin:13px 0 0"><strong>{_h(report["finding"])}</strong></p>\n    <p class="muted">“Only” counts unmatched copies of exact whole rows. A changed field can contribute one on both sides. Empty strings and NULL are distinct. Explicit mode compares by position.</p>
    </section>
    """.rstrip()


def render(report, *, example=None, links=()):
    """Only the public gallery passes curated, nonprivate examples."""
    repo = "https://github.com/abdallah-mosulhy/duckdb-csv-witness"
    src = report["source"]
    title = "CSV import comparison"
    introduction = "The same bytes were read four ways. Each result is checked against a separate CSV parse using your declared dialect."
    nav = sample = install = ""
    if example:
        title, introduction, fixture, filename = example
        nav = (
            '<nav aria-label="Test cases">'
            + "".join(
                '<a href="'
                + _h(f)
                + '"'
                + (' aria-current="page"' if f == filename else "")
                + ">"
                + _h(k)
                + "</a>"
                for k, f in links
            )
            + "</nav>"
        )
        sample = (
            '<section class="panel fixture"><p class="tag">SYNTHETIC INPUT · UTF-8</p><pre>'
            + _h(fixture)
            + "</pre></section>"
        )
        install = f"""<section class="panel"><h2>Audit your own file locally</h2>
        <p>This example is a saved result. Install the Python CLI and run the check on your machine. The output contains counts and locations without input values.</p>
        <pre>python -m pip install {repo}/releases/download/v1.0.0/duckdb_csv_witness-1.0.0-py3-none-any.whl
csv-witness your.csv --key 1 --html audit.html</pre></section>"""
    meta = []
    for label, obj in report["sniff"].items():
        msg = ("Default sample" if label == "default" else "Full sample") + " — "
        if obj:
            msg += f"{obj['delimiter']}, skip {obj['skip']}, header " + (
                "yes" if obj["header"] else "no"
            )
        else:
            msg += "sniffer could not finish"
        meta.append('<p class="muted">' + _h(msg) + "</p>")
    bad = ""
    if src["irregular"]:
        samples = ", ".join(_span(r["lines"]) for r in src["irregular_examples"])
        bad = f'<p class="muted">{src["irregular"]} irregular widths. Example lines {_h(samples)}.</p>'
    detail = []
    for mode, p in report["probes"].items():
        if p["state"] != "match":
            evidence = _evidence(p)
            detail.append(
                f"<details open><summary>{TITLES[mode]} · {_h(p['state'])}</summary><ul>{evidence}</ul></details>"
            )
    sql = report["verified_sql"]
    if sql:
        remedy = (
            "<h2>Verified all-text query</h2><p>This positional query reproduced the declared rows, including order and duplicates. Bind one literal local filename to <code>?</code>. Use the same bytes and DuckDB version. Review before converting types.</p><pre>"
            + _h(sql)
            + "</pre>"
        )
    else:
        remedy = "<h2>No verified query</h2><p>Review irregular rows and your chosen delimiter, header and quoting rules. No automatic repair was applied.</p>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>{_h(title)} · CSV Witness</title><style>{STYLE}</style>
</head>
<body>
<header><strong><span class="logo"></span>CSV Witness</strong><a href="{repo}" rel="noreferrer">GitHub ↗</a></header>
<main>
<h1>{_h(title)}</h1><p class="lead">{_h(introduction)}</p>
{nav}
<div class="inputs" style="{"grid-template-columns:1fr" if not example else ""}">
{sample}
<section class="panel">
<p class="tag">DIALECT CHECK · DUCKDB {_h(report["duckdb"])}</p>
<div class="meta"><span>Declared {_h(report["delimiter"])}</span><span>Header {"yes" if src["header"] else "no"}</span><span>{src["lines"]} physical lines</span></div>
{"".join(meta)}{bad}
<p class="muted">The sniffer describes its guess. The table below measures actual reads.</p>
</section></div>
{_summary(report)}
<div class="pair">{"".join(detail)}</div>
<section class="panel recipe">{remedy}</section>
{install}
<footer>CSV Witness · Physical lines and data positions start at 1. Values are compared as text after materialization.</footer>
</main></body></html>
"""
