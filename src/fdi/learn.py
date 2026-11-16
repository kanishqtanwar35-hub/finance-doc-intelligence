"""Learn label vocabulary from an accountant's corrections.

When a corrected value is found on the page, the label printed next to it is
proposed as a new alias for that field. A proposal is kept only if it passes a
regression gate: re-running extraction over every previously verified document
must give strictly better results, and nothing may get worse. Nothing is
retrained; the system gains vocabulary, and every learned alias is a readable
line in a JSON file that can be reviewed or deleted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

from .extract import _doc_number, extract, zones
from .metrics import same
from .parse import parse_date, parse_money, parse_number
from .schema import HEADER_FIELDS, LINE_FIELDS
from .text import Page, Seg
from .vocab import DOC_TYPES, Vocab, match_label, normalise


@dataclass(frozen=True)
class Proposal:
    kind: str
    key: str | None
    alias: str
    why: str


def _clean_label(text: str) -> str | None:
    t = re.sub(r"[@(]\s*\d+(\.\d+)?\s*%\)?", "", text)  # "CGST @ 9%" -> "CGST"
    t = normalise(t).strip(" :#-")
    if not t or len(t) > 32 or len(t.split()) > 4 or not re.search(r"[a-z]", t) or re.search(r"\d", t):
        return None
    return t


def _label_candidates(page: Page, li: int, si: int, value_text: str) -> list[str]:
    """Labels that could belong to the value in segment (li, si): the text before it in
    the same segment, the segment to its left, or the segment stacked above it."""
    ln = page.lines[li]
    seg = ln.segs[si]
    out = []
    pos = seg.text.rfind(value_text)
    if pos > 0:
        out.append(seg.text[:pos])
    if si > 0:
        out.append(ln.segs[si - 1].text)
    for up in page.lines[max(0, li - 2): li][::-1]:
        hit = next((s for s in up.segs if abs(s.x0 - seg.x0) <= 12), None)
        if hit is not None and seg.top - hit.bottom < 2.4 * seg.size:
            out.append(hit.text)
            break
    return [c for c in (_clean_label(x) for x in out) if c]


def _score(pred: dict, truth: dict) -> tuple[int, int]:
    ok = sum(same(f, pred.get(f), truth.get(f)) for f in HEADER_FIELDS)
    pl, tl = pred["line_items"], truth["line_items"]
    for i in range(max(len(pl), len(tl))):
        p = pl[i] if i < len(pl) else {}
        t = tl[i] if i < len(tl) else {}
        ok += sum(same(f, p.get(f), t.get(f)) for f in LINE_FIELDS)
    return ok, -len(pred.get("inferred", []))


def total_score(items: list[tuple[Page, dict]], vocab: Vocab) -> tuple[int, int]:
    a = b = 0
    for page, truth in items:
        s = _score(extract(page, vocab).model_dump(mode="json"), truth)
        a += s[0]; b += s[1]
    return a, b


def propose(page: Page, truth: dict, vocab: Vocab) -> list[Proposal]:
    pred = extract(page, vocab).model_dump(mode="json")
    table, top, bottom = zones(page, vocab)
    segs = list(page.all_segs())
    typical = median(s.size for s in segs) if segs else 9
    out: list[Proposal] = []
    wrong = lambda f: (not same(f, pred.get(f), truth.get(f)) or f in pred["inferred"]) and truth.get(f) is not None
    t = truth["doc_type"]

    if pred["doc_type"] != t and t in DOC_TYPES:
        zone = [s for s in segs if s.top < segs[0].top + 0.30 * min(page.height, 842)]
        for s in sorted(zone, key=lambda s: (-s.size, s.top))[:3]:
            if ":" not in s.text and not re.search(r"\d", s.text) and 1 <= len(s.text.split()) <= 5:
                out.append(Proposal("title", t, normalise(s.text), "document type corrected"))

    def from_value(field: str, kind: str, key: str | None, is_value, lines):
        if not wrong(field):
            return
        for ln in lines:
            for si, seg in enumerate(ln.segs):
                shown = is_value(seg.text)
                if shown:
                    for lab in _label_candidates(page, ln.index, si, shown):
                        out.append(Proposal(kind, key, lab, f"{field} corrected"))

    num = lambda want: (lambda txt: want if (_doc_number(txt) == want or txt.rstrip().endswith(want)) else None)
    if t in DOC_TYPES:
        from_value("doc_number", "doc_number", t, num(truth["doc_number"]), top)
    if truth.get("reference"):
        from_value("reference", "reference", None, num(truth["reference"]), top)

    def date_value(txt):
        d = parse_date(txt)
        if d is None or d.isoformat() != truth["doc_date"]:
            return None
        m = re.search(r"\d", txt)  # the label, if any, is whatever precedes the first digit or month name
        month = re.search(r"(?i)\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", txt)
        start = min(x.start() for x in (m, month) if x)
        return txt[start:]
    from_value("doc_date", "doc_date", None, date_value, top)

    for field in ("subtotal", "total"):
        if wrong(field):
            for ln in bottom:
                if len(ln.segs) > 1 and same(field, parse_money(ln.segs[-1].text), truth[field]):
                    lab = _clean_label(ln.segs[0].text)
                    if lab:
                        out.append(Proposal(field, None, lab, f"{field} corrected"))

    titles = {a for d in DOC_TYPES for a in vocab.aliases("title", d)}
    for role in ("seller", "buyer"):
        field = f"{role}_name"
        if not wrong(field):
            continue
        name = truth[field]
        for ln in top:
            for si, seg in enumerate(ln.segs):
                if not seg.text.rstrip().casefold().endswith(name.casefold()):
                    continue
                for lab in _label_candidates(page, ln.index, si, seg.text[-len(name):]):
                    above = next((s for s in segs if normalise(s.text).strip(" :") == lab), None)
                    if lab in titles or (above is not None and above.size >= 1.25 * typical):
                        continue  # a heading above the letterhead is a title, not a party label
                    out.append(Proposal(role, None, lab, f"{field} corrected"))

    if table and len(table.rows) == len(truth["line_items"]):
        parsers = dict(qty=parse_number, rate=parse_money, amount=parse_money, gst_rate=parse_number)
        current = {c.key for c in table.cols}
        for k, parse in parsers.items():
            if k in current or all(l.get(k) is None for l in truth["line_items"]):
                continue
            for ci, c in enumerate(table.cols):
                hits = sum(same(k, parse(r.get(ci)), l.get(k)) for r, l in zip(table.rows, truth["line_items"]))
                lab = _clean_label(c.header)
                if lab and hits == len(table.rows):
                    out.append(Proposal("col", k, lab, f"line {k} corrected"))
    seen, uniq = set(), []
    for p in out:
        k = (p.kind, p.key, p.alias)
        if k not in seen and p.alias not in vocab.aliases(p.kind, p.key):
            seen.add(k); uniq.append(p)
    return uniq


def learn(corrections: list[tuple[Page, dict]], vocab: Vocab, verified: list[tuple[Page, dict]] | None = None,
          log: list | None = None) -> dict:
    """Apply corrections one document at a time. `verified` is the regression set."""
    pool = list(verified or [])
    rejected: set[tuple] = set()
    accepted = tried = 0
    for page, truth in corrections:
        pool.append((page, truth))
        base = total_score(pool, vocab)
        progress = True
        while progress:
            progress = False
            for p in propose(page, truth, vocab):
                k = (p.kind, p.key, p.alias)
                if k in rejected:
                    continue
                tried += 1
                vocab.add(p.kind, p.key, p.alias)
                new = total_score(pool, vocab)
                if new > base:
                    base, accepted, progress = new, accepted + 1, True
                    if log is not None:
                        log.append(dict(kind=p.kind, key=p.key, alias=p.alias, why=p.why, source=truth.get("id", "")))
                    break  # re-read the page with the new alias before proposing more
                vocab.remove(p.kind, p.key, p.alias)
                rejected.add(k)
    return dict(documents=len(corrections), proposals_tried=tried, aliases_accepted=accepted, aliases_rejected=len(rejected))
