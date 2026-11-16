"""Command line: python -m fdi process <folder> --excel out.xlsx"""
from __future__ import annotations

import argparse
import json
import pickle
from pathlib import Path

from .export import to_excel
from .learn import learn
from .pipeline import process_pages
from .text import load_page
from .vocab import Vocab


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fdi", description="Classify, extract and check accounting documents.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="read every PDF in a folder")
    p.add_argument("folder")
    p.add_argument("--excel", help="write an Excel workbook")
    p.add_argument("--json", help="write a JSON file")
    p.add_argument("--learned", default="learned_aliases.json", help="vocabulary learned from corrections")
    l = sub.add_parser("learn", help="learn from a corrected document")
    l.add_argument("pdf")
    l.add_argument("corrected_json", help="the document's correct fields, same shape as the JSON output")
    l.add_argument("--learned", default="learned_aliases.json")
    l.add_argument("--verified", default="verified", help="folder of earlier corrections used as the regression gate")
    a = ap.parse_args(argv)

    vocab = Vocab(a.learned)
    if a.cmd == "process":
        files = sorted(Path(a.folder).glob("*.pdf"))
        results = process_pages([load_page(f) for f in files], vocab)
        for r in results:
            errs = sorted(r.errors())
            print(f"{Path(r.doc.source).name:30} {r.doc.doc_type:15} {r.doc.doc_number or '-':20} "
                  f"{'OK' if not r.flags else 'REVIEW: ' + ', '.join(errs or ['warnings'])}")
        if a.excel:
            to_excel(results, a.excel)
        if a.json:
            Path(a.json).write_text(json.dumps(
                [dict(r.doc.model_dump(mode="json"), flags=[f.model_dump() for f in r.flags]) for r in results], indent=1))
        return 0

    store = Path(a.verified)
    store.mkdir(parents=True, exist_ok=True)
    verified = [pickle.loads(f.read_bytes()) for f in sorted(store.glob("*.pkl"))]
    page, truth = load_page(a.pdf), json.loads(Path(a.corrected_json).read_text())
    log: list = []
    report = learn([(page, truth)], vocab, verified, log)
    (store / f"{Path(a.pdf).stem}.pkl").write_bytes(pickle.dumps((page, truth)))
    vocab.save()
    for e in log:
        print(f"learned: '{e['alias']}' -> {e['kind']}{'/' + e['key'] if e['key'] else ''}  ({e['why']})")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
