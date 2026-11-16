"""Print every disagreement with ground truth for a split (development aid)."""
import sys
from pathlib import Path

from common import load_split
from fdi.metrics import same
from fdi.pipeline import process_pages
from fdi.schema import HEADER_FIELDS, LINE_FIELDS, Document
from fdi.validate import ERROR_RULES, validate, validate_batch
from fdi.vocab import Vocab

data, split = Path(sys.argv[1]), sys.argv[2]
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 40
truths, pages, _ = load_split(data, split)
res = process_pages(pages, Vocab(sys.argv[4]) if len(sys.argv) > 4 else Vocab())
gt_docs = [Document.model_validate({k: v for k, v in t.items() if k in Document.model_fields}) for t in truths]
oracle = [{f.rule for f in validate(d) if f.severity == "error"} for d in gt_docs]
for i, fl in validate_batch(gt_docs).items():
    oracle[i] |= {f.rule for f in fl}
shown = 0
for t, r, o in zip(truths, res, oracle):
    p = r.doc.model_dump(mode="json")
    diffs = [f"{f}: got={p[f]!r} want={t[f]!r}" for f in HEADER_FIELDS if not same(f, p[f], t[f])]
    pl, tl = p["line_items"], t["line_items"]
    if len(pl) != len(tl):
        diffs.append(f"line count got={len(pl)} want={len(tl)}")
    for j, (a, b) in enumerate(zip(pl, tl), 1):
        diffs += [f"line{j}.{f}: got={a[f]!r} want={b[f]!r}" for f in LINE_FIELDS if not same(f, a[f], b[f])]
    fired, planted = r.errors() & set(ERROR_RULES), set(t["planted"])
    if fired != planted:
        diffs.append(f"FLAGS fired={sorted(fired)} planted={sorted(planted)}")
    if o != planted:
        diffs.append(f"ORACLE fired={sorted(o)} planted={sorted(planted)}")
    if diffs and shown < limit:
        shown += 1
        print(f"--- {t['id']} {t['vendor']} {t['doc_type']} {'SCAN' if t['scanned'] else ''}")
        for d in diffs:
            print("   ", d)
