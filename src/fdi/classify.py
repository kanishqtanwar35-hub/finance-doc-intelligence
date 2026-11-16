"""Document type from titles, number labels and cue phrases."""
from __future__ import annotations

from statistics import median

from .text import Page
from .vocab import DOC_TYPES, Vocab, match_label, normalise


def classify(page: Page, vocab: Vocab) -> tuple[str, dict[str, float]]:
    scores = {t: 0.0 for t in DOC_TYPES}
    segs = list(page.all_segs())
    if not segs:
        return "unknown", scores
    typical = median(s.size for s in segs)
    title_zone = segs[0].top + 0.30 * min(page.height, 842)
    for seg in segs:
        norm = normalise(seg.text)
        for t in DOC_TYPES:
            if seg.top < title_zone and norm in vocab.aliases("title", t):
                scores[t] += 3.0 if seg.size >= 1.25 * typical else 1.5
            if match_label(seg.text, vocab.aliases("doc_number", t)):
                scores[t] += 1.0
    body = " ".join(normalise(ln.text) for ln in page.lines)
    for t in DOC_TYPES:
        scores[t] += sum(1.0 for cue in vocab.aliases("cue", t) if cue in body)
    best = max(DOC_TYPES, key=lambda t: scores[t])
    return (best if scores[best] > 0 else "unknown"), scores
