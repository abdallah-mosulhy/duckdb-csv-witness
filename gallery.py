"""Build the public pages from synthetic, nonprivate fixtures only."""

from pathlib import Path

from csv_witness import DEMO, audit
from witness_report import render

CASES = [
    (
        "Lost rows",
        "index.html",
        "Three lines in. Zero rows out.",
        "A semicolon appears in one value of a single-column CSV. Compare automatic reading, a full sample and an explicit schema.",
        DEMO,
    ),
    (
        "Changed decimals",
        "decimals.html",
        "The row count looks right.",
        "Two prices change their spelling after type inference. Match by the first column to locate the changed cells.",
        b"item,price\ntea,1.00\npie,2.30\n",
    ),
    (
        "Wider records",
        "wider.html",
        "Where did the first record go?",
        "Later rows grow an extra field. Inspect which lines differ and why a fixed-width recipe is withheld.",
        b"id,role\na,dev\nb,owner,x\nc,test,y\n",
    ),
    (
        "Late quote",
        "late.html",
        "One quoted comma after 21,000 rows.",
        "The first field with an embedded comma arrives late. Default sampling fails on this fixture. A full sample recovers the original records.",
        b"n,p\n" + b"x,y\n" * 21000 + b'a,"hello,world"\n',
    ),
]


def build():
    links = [(name, path) for name, path, *_ in CASES]
    for _, path, title, lead, data in CASES:
        report = audit(data, key=None if path == "late.html" else 1)
        source = (
            data.decode()
            if path != "late.html"
            else 'n,p\nx,y  [repeated 21,000 times]\na,"hello,world"'
        )
        body = render(report, example=(title, lead, source, path), links=links)
        Path(path).write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build()
