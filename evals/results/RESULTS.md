# Results

_Measured 2026-11-16 on a synthetic corpus of 632 documents (112 of them noisy scans). Reproduce with `python evals/run_eval.py`._

**Extraction and error detection**

| Test set | Docs | Type accuracy | Header field F1 | Line field F1 | Line items fully correct | Documents with zero errors (95% CI) | Error detection precision / recall |
|---|---|---|---|---|---|---|---|
| Known vendors, digital PDF | 165 | 100.0% | 1.000 | 1.000 | 100.0% | 100.0% (97.7% to 100.0%) | 1.000 / 1.000 |
| Known vendors, scanned | 35 | 100.0% | 0.997 | 0.984 | 92.4% | 82.9% (67.3% to 91.9%) | 0.857 / 1.000 |
| Unseen vendors, before any correction | 200 | 0.0% | 0.708 | 0.998 | 99.0% | 0.0% (0.0% to 1.9%) | 1.000 / 0.815 |
| Unseen vendors, after learning, digital PDF | 162 | 100.0% | 1.000 | 1.000 | 100.0% | 100.0% (97.7% to 100.0%) | 1.000 / 1.000 |
| Unseen vendors, after learning, scanned | 38 | 100.0% | 0.989 | 0.988 | 94.9% | 79.0% (63.7% to 88.9%) | 1.000 / 1.000 |

**Learning curve on unseen vendors** (corrected documents fed in, measured on 200 other documents from the same vendors)

| Corrected documents | Labels learned | Header field F1 | Type accuracy | Documents with zero errors | Known vendors, header F1 |
|---|---|---|---|---|---|
| 0 | 0 | 0.708 | 0.0% | 0.0% | 1.000 |
| 6 | 23 | 0.873 | 66.5% | 48.0% | 1.000 |
| 12 | 30 | 0.939 | 89.0% | 64.0% | 1.000 |
| 24 | 35 | 0.950 | 92.0% | 77.5% | 1.000 |
| 48 | 40 | 0.996 | 100.0% | 91.5% | 1.000 |
| 72 | 42 | 0.998 | 100.0% | 96.0% | 1.000 |

**Error detection by rule** (end to end: the check runs on what was extracted, so a misread scan can cause a false alarm)

| Rule | Planted errors | Precision | Recall |
|---|---|---|---|
| line_math | 20 | 0.769 to 1.000 | 1.000 |
| subtotal_sum | 16 | 1.000 | 1.000 |
| tax_math | 15 | 1.000 | 1.000 |
| total_sum | 21 | 1.000 | 1.000 |
| gstin_invalid | 11 | 1.000 | 1.000 |
| tax_type | 20 | 1.000 | 1.000 |
| duplicate | 14 | 1.000 | 1.000 |
| quote_mismatch | 14 | 1.000 | 1.000 |

- Validator on ground-truth fields (rule logic alone): precision 1.000, recall 1.000 on known vendors; 1.000 and 1.000 on unseen vendors.
- False alarms on clean documents, known vendors, end to end: 0.8%.
- Speed: digital page read in 13 ms (median), scanned page with OCR in 2.1 s (median), extraction plus checks in 1.2 ms per document. 2 vCPU container, Tesseract 5; page reads were run two at a time.
