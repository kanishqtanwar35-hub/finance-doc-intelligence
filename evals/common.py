"""Shared helpers for the evaluation scripts: cached page loading and scoring."""
from __future__ import annotations

import json
import pickle
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from fdi.metrics import score_detection, score_extraction
from fdi.pipeline import process_pages
from fdi.schema import Document
from fdi.text import load_page
from fdi.validate import validate, validate_batch
from fdi.vocab import Vocab


def _load(path):
    t = time.perf_counter()
    page = load_page(path)
    return page, time.perf_counter() - t


def load_split(data: Path, split: str, workers: int = 2):
    """Returns (truths, pages, seconds per page). Parsed pages are cached because OCR is slow."""
    truths = json.loads((data / split / "truth.json").read_text())
    cache = data / split / "pages.pkl"
    if cache.exists():
        pages, secs = pickle.loads(cache.read_bytes())
    else:
        with ProcessPoolExecutor(workers) as ex:
            out = list(ex.map(_load, [str(data / t["file"]) for t in truths], chunksize=4))
        pages, secs = [o[0] for o in out], [o[1] for o in out]
        cache.write_bytes(pickle.dumps((pages, secs)))
    return truths, pages, secs


def evaluate(truths, pages, vocab: Vocab, subset=None) -> dict:
    idx = [i for i, t in enumerate(truths) if subset is None or subset(t)]
    results = process_pages(pages, vocab)  # whole batch, so batch rules see every document
    preds = [results[i].doc.model_dump(mode="json") for i in idx]
    tr = [truths[i] for i in idx]
    out = score_extraction(preds, tr)
    out["detection_end_to_end"] = score_detection([results[i].errors() for i in idx], [set(t["planted"]) for t in tr])
    return out


def oracle_detection(truths) -> dict:
    """Validator run on the ground-truth fields: isolates rule logic from extraction mistakes."""
    docs = []
    for t in truths:
        d = Document.model_validate({k: v for k, v in t.items() if k in Document.model_fields})
        docs.append(d)
    fired = [{f.rule for f in validate(d) if f.severity == "error"} for d in docs]
    for i, flags in validate_batch(docs).items():
        fired[i] |= {f.rule for f in flags}
    return score_detection(fired, [set(t["planted"]) for t in truths])
