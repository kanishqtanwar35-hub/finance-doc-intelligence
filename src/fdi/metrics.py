"""Scoring against ground truth: field-level precision/recall/F1, strict line-item
match, zero-error document rate, classification and error-detection quality."""
from __future__ import annotations

import re
from collections import defaultdict

from .schema import HEADER_FIELDS, LINE_FIELDS
from .validate import ERROR_RULES

NUMERIC = {"subtotal", "cgst", "sgst", "igst", "total", "qty", "rate", "amount", "gst_rate"}


def same(field: str, got, want) -> bool:
    if got is None or want is None:
        return got is None and want is None
    if field in NUMERIC:
        return abs(float(got) - float(want)) <= 0.005
    norm = lambda s: re.sub(r"\s+", " ", str(s)).strip(" .,:;").casefold()
    return norm(got) == norm(want)


class Counter:
    def __init__(self):
        self.tp = self.fp = self.fn = 0

    def add(self, field, got, want):
        if want is None and got is None:
            return True
        ok = same(field, got, want)
        if ok:
            self.tp += 1
        else:
            self.fp += got is not None
            self.fn += want is not None
        return ok

    def merge(self, other):
        self.tp += other.tp; self.fp += other.fp; self.fn += other.fn

    def prf(self):
        p = self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0
        r = self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0
        f = 2 * p * r / (p + r) if p + r else 0.0
        return dict(precision=round(p, 4), recall=round(r, 4), f1=round(f, 4), support=self.tp + self.fn)


def score_extraction(preds: list[dict], truths: list[dict]) -> dict:
    """preds and truths are aligned lists of plain dicts (Document.model_dump(mode='json'))."""
    header = defaultdict(Counter)
    line = defaultdict(Counter)
    lines_total = lines_exact = docs_clean = 0
    type_conf = defaultdict(lambda: defaultdict(int))
    wrong_docs = []
    for pred, truth in zip(preds, truths):
        clean = True
        type_conf[truth["doc_type"]][pred["doc_type"]] += 1
        for f in HEADER_FIELDS:
            clean &= header[f].add(f, pred.get(f), truth.get(f))
        pl, tl = pred.get("line_items", []), truth["line_items"]
        for i in range(max(len(pl), len(tl))):
            p = pl[i] if i < len(pl) else {}
            t = tl[i] if i < len(tl) else {}
            ok = True
            for f in LINE_FIELDS:
                ok &= line[f].add(f, p.get(f), t.get(f))
            if i < len(tl):
                lines_total += 1
                lines_exact += ok and i < len(pl)
            clean &= ok
        docs_clean += clean
        if not clean:
            wrong_docs.append(truth.get("id"))
    h_all, l_all = Counter(), Counter()
    for c in header.values(): h_all.merge(c)
    for c in line.values(): l_all.merge(c)
    types = sorted(type_conf)
    f1s, correct = [], 0
    for t in types:
        tp = type_conf[t][t]; correct += tp
        fn = sum(type_conf[t].values()) - tp
        fp = sum(type_conf[o][t] for o in types if o != t)
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    n = len(truths)
    return dict(
        documents=n,
        header_micro=h_all.prf(), line_micro=l_all.prf(),
        header_fields={f: header[f].prf() for f in HEADER_FIELDS},
        line_fields={f: line[f].prf() for f in LINE_FIELDS},
        line_item_exact_match=round(lines_exact / lines_total, 4) if lines_total else 0.0,
        line_items=lines_total,
        zero_error_documents=round(docs_clean / n, 4) if n else 0.0,
        doc_type_accuracy=round(correct / n, 4) if n else 0.0,
        doc_type_macro_f1=round(sum(f1s) / len(f1s), 4) if f1s else 0.0,
        confusion={t: dict(type_conf[t]) for t in types},
        wrong_documents=wrong_docs,
    )


def score_detection(fired: list[set[str]], planted: list[set[str]]) -> dict:
    """Per-rule and overall precision/recall of the validator against planted errors."""
    per = {r: Counter() for r in ERROR_RULES}
    any_c = Counter()
    for f, p in zip(fired, planted):
        f = f & set(ERROR_RULES)
        for r in ERROR_RULES:
            if r in f and r in p: per[r].tp += 1
            elif r in f: per[r].fp += 1
            elif r in p: per[r].fn += 1
        if f and p: any_c.tp += 1
        elif f: any_c.fp += 1
        elif p: any_c.fn += 1
    total = Counter()
    for c in per.values(): total.merge(c)
    clean = sum(1 for p in planted if not p)
    false_alarm = sum(1 for f, p in zip(fired, planted) if not p and f & set(ERROR_RULES))
    return dict(rules={r: per[r].prf() for r in ERROR_RULES}, micro=total.prf(), document_level=any_c.prf(),
                false_alarm_rate_on_clean_documents=round(false_alarm / clean, 4) if clean else 0.0,
                clean_documents=clean, documents_with_planted_error=len(planted) - clean)
