"""Turn evals/results/results.json into a readable table and paste it into the README.

Every number in the README's results section comes from this script, so the
write-up cannot drift from what was measured.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
pct = lambda x: f"{100 * x:.1f}%"


def row(name: str, s: dict) -> str:
    d = s["detection_end_to_end"]
    lo, hi = s["zero_error_documents_ci95"]
    return (f"| {name} | {s['documents']} | {pct(s['doc_type_accuracy'])} | {s['header_micro']['f1']:.3f} | "
            f"{s['line_micro']['f1']:.3f} | {pct(s['line_item_exact_match'])} | {pct(s['zero_error_documents'])} "
            f"({pct(lo)} to {pct(hi)}) | {d['micro']['precision']:.3f} / {d['micro']['recall']:.3f} |")


def render(r: dict) -> str:
    c = r["corpus"]
    out = [f"_Measured {r['generated']} on a synthetic corpus of {sum(v['documents'] for v in c.values())} documents "
           f"({sum(v['scanned'] for v in c.values())} of them noisy scans). Reproduce with `python evals/run_eval.py`._", ""]
    head = ("| Test set | Docs | Type accuracy | Header field F1 | Line field F1 | Line items fully correct | "
            "Documents with zero errors (95% CI) | Error detection precision / recall |")
    out += ["**Extraction and error detection**", "", head, "|---|---|---|---|---|---|---|---|"]
    out.append(row("Known vendors, digital PDF", r["test_core"]["digital"]))
    out.append(row("Known vendors, scanned", r["test_core"]["scanned"]))
    out.append(row("Unseen vendors, before any correction", r["test_new_before_learning"]["all"]))
    out.append(row("Unseen vendors, after learning, digital PDF", r["test_new_after_learning"]["digital"]))
    out.append(row("Unseen vendors, after learning, scanned", r["test_new_after_learning"]["scanned"]))
    out += ["", "**Learning curve on unseen vendors** (corrected documents fed in, measured on 200 other documents from the same vendors)", "",
            "| Corrected documents | Labels learned | Header field F1 | Type accuracy | Documents with zero errors | Known vendors, header F1 |",
            "|---|---|---|---|---|---|"]
    for p in r["learning_curve"]:
        out.append(f"| {p['corrected_documents']} | {p['learned_aliases']} | {p['test_new_header_f1']:.3f} | "
                   f"{pct(p['test_new_doc_type_accuracy'])} | {pct(p['test_new_zero_error_documents'])} | {p['test_core_header_f1']:.3f} |")
    rules_core = r["test_core"]["all"]["detection_end_to_end"]["rules"]
    rules_new = r["test_new_after_learning"]["all"]["detection_end_to_end"]["rules"]
    out += ["", "**Error detection by rule** (end to end: the check runs on what was extracted, so a misread scan can cause a false alarm)", "",
            "| Rule | Planted errors | Precision | Recall |", "|---|---|---|---|"]
    for rule in rules_core:
        tp = sum(x[rule]["support"] for x in (rules_core, rules_new))
        p_ = [x[rule]["precision"] for x in (rules_core, rules_new)]
        r_ = [x[rule]["recall"] for x in (rules_core, rules_new)]
        span = lambda v: f"{v[0]:.3f}" if min(v) == max(v) else f"{min(v):.3f} to {max(v):.3f}"
        out.append(f"| {rule} | {tp} | {span(p_)} | {span(r_)} |")
    o = r["oracle_detection"]
    fa = r["test_core"]["all"]["detection_end_to_end"]["false_alarm_rate_on_clean_documents"]
    lat = r["latency_seconds"]
    out += ["",
            f"- Validator on ground-truth fields (rule logic alone): precision {o['test_core']['micro']['precision']:.3f}, "
            f"recall {o['test_core']['micro']['recall']:.3f} on known vendors; {o['test_new']['micro']['precision']:.3f} and "
            f"{o['test_new']['micro']['recall']:.3f} on unseen vendors.",
            f"- False alarms on clean documents, known vendors, end to end: {pct(fa)}.",
            f"- Speed: digital page read in {lat['read_digital_page']['p50'] * 1000:.0f} ms (median), scanned page with OCR in "
            f"{lat['read_scanned_page_with_ocr']['p50']:.1f} s (median), extraction plus checks in "
            f"{lat['extract_and_validate_per_document'] * 1000:.1f} ms per document. {lat['note']}."]
    return "\n".join(out)


if __name__ == "__main__":
    results = json.loads((HERE / "results" / "results.json").read_text())
    block = render(results)
    (HERE / "results" / "RESULTS.md").write_text("# Results\n\n" + block + "\n")
    readme = ROOT / "README.md"
    if readme.exists():
        text = readme.read_text()
        new = re.sub(r"(<!-- results:start -->).*?(<!-- results:end -->)", lambda m: m.group(1) + "\n" + block + "\n" + m.group(2), text, flags=re.S)
        readme.write_text(new)
    print(block)
