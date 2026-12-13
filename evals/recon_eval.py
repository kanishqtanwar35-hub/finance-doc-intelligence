"""Score the three-way match against planted answers.

    python synth/recon.py --out data/recon
    python evals/recon_eval.py --data data/recon          # several folders are pooled

A document counts as correct only if the right bill, register rows and GSTR-2B entry were put
together, the status is right, and the right party is named to act.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from pathlib import Path

from fdi.ledger import read_books, read_gstr2b
from fdi.workflow import run


def found(g) -> tuple:
    """The files and rows a group joined, in the same form as the truth file."""
    books = g.get("books")
    rows = [int(n) for r in ([books] + books.duplicates if books else []) for n in re.findall(r"\d+", r.where.rsplit("row", 1)[1])]
    portal = g.get("2b")
    return (g.get("bill").where if g.get("bill") else None, tuple(sorted(rows)), (portal.gstin, portal.number) if portal else None)


def score(cases: list[dict], groups, with_bills: bool) -> dict:
    by_key = {found(g): g for g in groups}
    per = defaultdict(lambda: [0, 0])
    joined = status = full = pointed_out = 0
    hinted = {w for g in groups if g.maybe for w in [found(g)[0], found(g)[2], *found(g)[1]] if w}
    wrong = []
    for c in cases:
        key = (c["bill"] if with_bills else None, tuple(sorted(c["books_rows"])), tuple(c["portal"]) if c["portal"] else None)
        g = by_key.get(key)
        act = c["who_acts"] if with_bills else c["who_acts_without_bills"]
        ok = bool(g) and g.status == c["status"] and g.fix == act
        joined += bool(g)
        status += bool(g) and g.status == c["status"]
        full += ok
        per[c["scenario"]][0] += ok
        per[c["scenario"]][1] += 1
        if not g:  # not joined, but does the workbook tell the reader where to look?
            pointed_out += bool(hinted & {key[0], key[2], *key[1]} - {None})
        if not ok:
            wrong.append(dict(scenario=c["scenario"], expected=[c["status"], act], got=[g.status, g.fix] if g else "joined wrongly"))
    clean = {(tuple(sorted(c["books_rows"])), tuple(c["portal"]) if c["portal"] else None) for c in cases if c["status"] == "Matched"}
    false_matched = sum(g.status == "Matched" and found(g)[1:] not in clean for g in groups)
    n = len(cases)
    return dict(documents=n, joined_correctly=joined, status_correct=status, fully_correct=full, not_joined_but_pointed_out=pointed_out,
                wrongly_reported_as_matched=false_matched, by_scenario={k: dict(correct=v[0], n=v[1]) for k, v in sorted(per.items())}, errors=wrong)


def exact_lookup(data: Path, cases: list[dict]) -> dict:
    """The usual spreadsheet method: look up GSTIN and invoice number exactly as typed."""
    portal = {(r.gstin, r.number) for r in read_gstr2b(data / "gstr2b.json")[0]}
    books = {int(r.where.rsplit(" ", 1)[1]): (r.gstin, r.number) for r in read_books(data / "purchase_register.xlsx")}
    both = [c for c in cases if c["books_rows"] and c["portal"]]
    hit = sum(books[c["books_rows"][0]] in portal for c in both)
    return dict(in_both=len(both), found=hit)


def evaluate(data: Path) -> dict:
    cases = json.loads((data / "truth.json").read_text(encoding="utf-8"))["cases"]
    booked = {c["bill"] for c in cases if c["books_rows"]}
    res = dict(exact_lookup=exact_lookup(data, cases))
    for label, pdfs in (("with_bills", [data / "bills" / c["bill"] for c in cases if c["bill"]]), ("without_bills", None)):
        t0 = time.perf_counter()
        r = run([data / "purchase_register.xlsx"], [data / "gstr2b.json"], pdfs, learned="no-learned-labels.json")
        seconds = time.perf_counter() - t0
        res[label] = dict(score(cases, r.groups, bool(pdfs)), seconds=round(seconds, 1), tally_vouchers=len(r.ready), tally_held_back=len(r.held),
                          tally_vouchers_already_booked=sum(g.get("bill").where in booked for g in r.ready))
    return res


def pool(a: dict, b: dict) -> dict:
    """Add up two results."""
    return {k: pool(a[k], b[k]) if isinstance(a.get(k), dict) and k in b else a[k] + b[k] if k in a and k in b else a.get(k, b.get(k))
            for k in {**a, **b}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", nargs="+", default=["data/recon"])
    ap.add_argument("--name", default="standard", help="name of this test set in the results file")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results" / "reconciliation.json"))
    a = ap.parse_args()
    res: dict = {}
    for d in a.data:
        one = evaluate(Path(d))
        res = pool(res, one) if res else one
    for label in ("with_bills", "without_bills"):
        print(label, {k: v for k, v in res[label].items() if k not in ("by_scenario", "errors")})
        print("   ", {k: f"{v['correct']}/{v['n']}" for k, v in res[label]["by_scenario"].items()})
    print("exact lookup", res["exact_lookup"])
    out = Path(a.out)
    saved = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    saved[a.name] = dict(generated=time.strftime("%Y-%m-%d"), **res)
    out.write_text(json.dumps(saved, indent=1) + "\n", encoding="utf-8", newline="\n")
