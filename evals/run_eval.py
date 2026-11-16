"""Run the full evaluation and write evals/results/results.json.

    python synth/generate.py --out data          # once
    python evals/run_eval.py --data data

Splits
  dev        core vendors, used while writing the rules (reported for transparency only)
  test_core  core vendors, never looked at during development
  test_new   vendors whose labels and titles the built-in dictionary has never seen
  feedback   corrected documents from those new vendors, used only by the learning loop
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import time
from pathlib import Path

from common import evaluate, load_split, oracle_detection
from fdi import __version__
from fdi.learn import learn
from fdi.pipeline import process_pages
from fdi.vocab import Vocab

KEEP = ["documents", "header_micro", "line_micro", "line_item_exact_match", "line_items", "zero_error_documents",
        "doc_type_accuracy", "doc_type_macro_f1", "header_fields", "line_fields", "confusion", "detection_end_to_end"]


def wilson(p: float, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def segment(truths, pages, vocab, subset=None) -> dict:
    r = evaluate(truths, pages, vocab, subset)
    out = {k: r[k] for k in KEEP}
    out["zero_error_documents_ci95"] = wilson(r["zero_error_documents"], r["documents"])
    out["line_item_exact_match_ci95"] = wilson(r["line_item_exact_match"], r["line_items"])
    return out


def full(truths, pages, vocab) -> dict:
    return dict(all=segment(truths, pages, vocab),
                digital=segment(truths, pages, vocab, lambda t: not t["scanned"]),
                scanned=segment(truths, pages, vocab, lambda t: t["scanned"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results" / "results.json"))
    a = ap.parse_args()
    data = Path(a.data)
    S = {s: load_split(data, s) for s in ("dev", "feedback", "test_core", "test_new")}
    res: dict = dict(version=__version__, generated=time.strftime("%Y-%m-%d"), python=platform.python_version(),
                     corpus={s: dict(documents=len(v[0]), scanned=sum(t["scanned"] for t in v[0]),
                                     with_planted_error=sum(bool(t["planted"]) for t in v[0])) for s, v in S.items()})

    base = Vocab()
    res["dev"] = full(S["dev"][0], S["dev"][1], base)
    res["test_core"] = full(S["test_core"][0], S["test_core"][1], base)
    res["test_new_before_learning"] = full(S["test_new"][0], S["test_new"][1], base)
    res["oracle_detection"] = {s: oracle_detection(S[s][0]) for s in ("test_core", "test_new")}

    # Learning curve: corrections are applied in file order; the dev split is the regression set.
    verified = list(zip(S["dev"][1], S["dev"][0]))
    fb = list(zip(S["feedback"][1], S["feedback"][0]))
    vocab, log, curve, done = Vocab(), [], [], 0
    steps = [0, 6, 12, 24, 48, len(fb)]
    for k in steps:
        if k > done:
            learn(fb[done:k], vocab, verified + fb[:done], log)
            done = k
        new = segment(S["test_new"][0], S["test_new"][1], vocab)
        core = segment(S["test_core"][0], S["test_core"][1], vocab)
        curve.append(dict(corrected_documents=k, learned_aliases=vocab.count_learned(),
                          test_new_header_f1=new["header_micro"]["f1"], test_new_doc_type_accuracy=new["doc_type_accuracy"],
                          test_new_zero_error_documents=new["zero_error_documents"],
                          test_new_detection_f1=new["detection_end_to_end"]["micro"]["f1"],
                          test_core_header_f1=core["header_micro"]["f1"],
                          test_core_zero_error_documents=core["zero_error_documents"]))
        print(curve[-1], flush=True)
    res["learning_curve"] = curve
    res["learned_aliases"] = log
    res["test_new_after_learning"] = full(S["test_new"][0], S["test_new"][1], vocab)
    res["test_core_after_learning"] = full(S["test_core"][0], S["test_core"][1], vocab)

    # Latency: page loading as measured when the cache was built, plus extraction and checks.
    t0 = time.perf_counter()
    for _ in range(3):
        process_pages(S["test_core"][1], base)
    per_doc = (time.perf_counter() - t0) / 3 / len(S["test_core"][1])
    tr, _, secs = S["test_core"]
    dig = sorted(s for s, t in zip(secs, tr) if not t["scanned"])
    scn = sorted(s for s, t in zip(secs, tr) if t["scanned"])
    pct = lambda xs, q: round(xs[min(len(xs) - 1, int(q * len(xs)))], 4) if xs else None
    res["latency_seconds"] = dict(
        read_digital_page=dict(p50=pct(dig, 0.5), p95=pct(dig, 0.95)),
        read_scanned_page_with_ocr=dict(p50=pct(scn, 0.5), p95=pct(scn, 0.95)),
        extract_and_validate_per_document=round(per_doc, 5),
        note="2 vCPU container, Tesseract 5; page reads were run two at a time")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1))
    print("wrote", a.out)


if __name__ == "__main__":
    main()
