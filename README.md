# CSV Witness · DuckDB CSV import diagnostics

**Did every CSV record make it into your table?** Compare four real DuckDB imports with a separate parse of the same bytes. Get physical line ranges for unmatched records, column numbers for changes under a unique key, and a tested all-text query when one reproduces the data.

[See four saved reports](https://abdallah-mosulhy.github.io/duckdb-csv-witness/) · [Download Python wheel](https://github.com/abdallah-mosulhy/duckdb-csv-witness/releases/download/v1.0.0/duckdb_csv_witness-1.0.0-py3-none-any.whl) · [Offline examples](https://github.com/abdallah-mosulhy/duckdb-csv-witness/releases/download/v1.0.0/csv-witness-examples.zip) · [العربية](README.ar.md) · [More examples](https://abdallah-mosulhy.github.io/kitfold-html/examples.html)

[![One CSV input → Compare four imports → Trace lost records](walkthrough.gif)](https://abdallah-mosulhy.github.io/duckdb-csv-witness/)

<details>
<summary>View the original still image</summary>

[![A three-line CSV with two declared records produces zero rows with detection and two rows with a verified schema](preview.png)](https://abdallah-mosulhy.github.io/duckdb-csv-witness/)

</details>

## Try a three-line failure

This [one-column input](example.csv) is valid comma-separated data.

```csv
action
login
stay;late
```

On DuckDB 1.4.5, 1.5.6 and 2.0.1 the sniffer selected semicolon and skipped two rows. The inferred table had two columns and **zero data rows**. Full sampling also missed both records. The explicit query returned both, in order.

Python 3.10+ with DuckDB 1.4.5 through 2.0.x. Install the release wheel in a virtual environment, or run `python -m pip install .` in a checkout.

```sh
python -m pip install https://github.com/abdallah-mosulhy/duckdb-csv-witness/releases/download/v1.0.0/duckdb_csv_witness-1.0.0-py3-none-any.whl
csv-witness --demo --require explicit
csv-witness --demo --sql
```

## Audit a local file

```sh
csv-witness orders.csv --key 1 --html audit.html
csv-witness events.tsv --delimiter tab --no-header --json > report.json
csv-witness orders.csv --require text
csv-witness orders.csv --sql
```

- Declare the **expected** delimiter (`comma`, `tab`, `semicolon`, `pipe`) and whether the first logical record contains names. Defaults are comma and a header. These settings control the reference and explicit read. The other probes make their own guesses.
- `--key 1` uses the first column to pair rows and identify changed fields. Keys must be nonempty and unique on both sides. A rewritten key appears as absent and new. The report explains when it cannot pair rows.
- `--limit N` shows up to N unmatched groups and candidate spans per group, plus N keyed differences. Default 5, maximum 100. Totals always cover all records.
- `--html audit.html` creates a new script-free, offline file. It refuses to overwrite existing files. `--json` writes the machine-readable report to stdout. `--sql` writes only a verified positional query with one filename parameter.

### Choose a CI check

| `--require` | What DuckDB reads | What equality tests |
| --- | --- | --- |
| `inferred` (default) | Automatic dialect and type detection | Materialized values cast back to text |
| `text` | Automatic dialect with `all_varchar=true` | Text without type inference |
| `full` | Text plus `sample_size=-1` | Text with full sampling |
| `explicit` | Fixed dialect and positional text schema | Record contents and order with empty strings preserved |

Exit **0** means the selected probe matched. **1** means it differed, failed or could not run. **2** indicates bad input, setup or I/O. A report can be produced on exit 1. With `--sql`, exit 0 means a verified recipe was printed and 1 means none was available. The optional key adds evidence without changing the verdict.

An intentional conversion can fail a strict check. For example, [decimal spellings](https://abdallah-mosulhy.github.io/duckdb-csv-witness/decimals.html) can change from `1.00` to `1.0` while preserving their numeric value. A [late quoted comma](https://abdallah-mosulhy.github.io/duckdb-csv-witness/late.html) can make default detection fail where full sampling succeeds. A [width change](https://abdallah-mosulhy.github.io/duckdb-csv-witness/wider.html) prevents an explicit recipe.

## Use a verified recipe in Python

```python
from pathlib import Path
import duckdb
from csv_witness import audit

path = Path("orders.csv")
report = audit(path.read_bytes(), delimiter="comma", header=True, key=1)
sql = report["verified_sql"]
if sql is None:
    raise ValueError("Review the CSV before importing")
with duckdb.connect() as db:
    rows = db.execute(sql, [str(path)]).fetchall()
```

Use a single stable, literal local path without glob characters or URI syntax. Keep the audited bytes and engine version unchanged. The query uses `f1`, `f2`, … and preserves empty fields as text. Map names and convert types after review. The returned SQL is independent of user-supplied column names.

## What the evidence means

- **Position.** Data records, columns and physical lines start at 1. A quoted record can span several lines. The first unequal position alone cannot establish which row disappeared.
- **Contents.** Compare exact row tuples including duplicates. A changed value contributes one unmatched copy on each side. If only one of three identical copies disappeared, all three locations are candidates. No arbitrary line is blamed.
- **Order and names.** Equal frequencies in a different sequence still fail. Header names must match for automatic reads when a header was declared. Explicit mode checks by position. An empty string differs from SQL NULL.
- **Independence.** Python’s strict CSV reader supplies the declared interpretation. Each probe loads a temporary DuckDB table before converting values to text, so projection optimization cannot mask conversions. `sniff_csv` provides separate diagnostic hints. It does not decide the verdict.

## Boundaries and privacy

One regular, uncompressed UTF-8 file with an optional BOM. Standard double quotes and doubled internal quotes. Blank physical records outside quoted fields count as one empty field. The reference interpretation can itself be wrong. Inspect preambles, comments and nonstandard escaping before relying on it.

Limit 16 MiB, 100,000 data records, 512 columns and one million fields including the header. Python's current CSV field-size limit also applies. Temporary snapshots and possible spill files use the local temporary directory during analysis. The tool makes no network calls, disables DuckDB extension auto-install and autoload, and uses one thread with parallel reading off. It does not model a multi-file scan, parallel scan, downstream SQL or application-specific type conversions.

Reports omit paths, column names, cell values and database error bodies. Counts, line locations, inferred delimiter, key positions and schema width can still reveal information. Review before sharing.

## Reproduce

```sh
python -m unittest -v
python gallery.py
```

Generate the gallery with DuckDB 2.0.1. Optional `node browser.cjs` uses Playwright with Chromium, Firefox and WebKit. Set `CHROME_CHANNEL=chrome` for installed Chrome. The saved examples require no JavaScript.

The fixtures exercise reported [prefix skipping](https://github.com/duckdb/duckdb/issues/25827) and [late quoting](https://github.com/duckdb/duckdb/issues/21000). See [DuckDB auto detection](https://duckdb.org/docs/current/data/csv/auto_detection), [CleverCSV](https://clevercsv.readthedocs.io/en/latest/) for dialect detection and [csvclean](https://csvkit.readthedocs.io/en/latest/scripts/csvclean.html) for checking irregular rows.

[MIT](LICENSE) · Independent community project

## Related tools

- [Pairshift](https://github.com/abdallah-mosulhy/pairshift) — See which text IDs become accidental matches after type inference.
- [Parquet Heads](https://github.com/abdallah-mosulhy/parquet-heads) — See which columns disappear when the first input file changes.
