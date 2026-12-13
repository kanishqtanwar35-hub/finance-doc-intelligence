# Finance Document Intelligence

Reads a mixed pile of invoices, quotations, purchase orders and credit notes, works out what each
document is, extracts the fields and line items, and checks that the numbers on the page actually
agree with each other. When a person corrects a field, the system learns the label it missed, and a
regression gate decides whether that lesson is kept.

I built this around one situation: an accountant at a CA firm receives paperwork from many vendors,
each with its own layout and its own words for the same thing ("Invoice No", "Voucher No", "Bill
Ref"), and has to key it in and catch the mistakes. The two expensive failure modes are a wrong
number entered silently and an arithmetic error on the document that nobody notices. The design
follows from that: prefer a blank field that goes to review over a confident guess, and do every
correctness check with plain arithmetic instead of a model.

## For CA firms

| Pain point | What this does |
|---|---|
| Keying in hundreds of vendor bills each month | Reads header fields and line items into Excel |
| Every vendor uses different labels | Learns a label from one correction |
| Wrong totals or tax booked unnoticed | Recalculates every line, subtotal, tax and total |
| Credit at risk from a bad GSTIN or the wrong tax type | Flags invalid GSTINs and IGST mixed up with CGST/SGST |
| The same bill paid twice | Flags a repeated seller and number in a batch |
| Vendors billing above their quotation | Compares billed rates with quoted rates |
| Matching GSTR-2B by hand, then working out who made the mistake | Compares the bill, the books and GSTR-2B, and names who has to act |
| Typing checked bills into Tally | Writes a Tally import file for bills that are not booked yet |
| Client papers leaving the office | Runs on your own computer, with no API key |

It has been measured on synthetic documents only, so trial it on a month you have already closed.
**[Read the CA firm guide](docs/ca-firm-guide.md)** for worked examples, the month-end steps, what each flag means, and confidentiality.

## What it does

```mermaid
flowchart LR
    A[PDF or scan] --> B[Words with positions<br/>pdfplumber or Tesseract]
    B --> C[Document type]
    C --> D[Header fields, parties,<br/>line items, totals]
    D --> E[Checks: arithmetic, GST,<br/>duplicates, quote match]
    E --> F{Clean?}
    F -- yes --> G[Excel / JSON]
    F -- no --> H[Review screen]
    H -- correction --> I[Propose label alias]
    I --> J{Regression gate}
    J -- better, nothing worse --> K[Vocabulary]
    K --> C
```

1. **Read.** Digital PDFs are read directly. Scans are deskewed and passed through Tesseract. Both
   produce the same structure (words with coordinates), so nothing downstream cares which it was.
2. **Classify.** Invoice, quotation, purchase order or credit note, from titles, number labels and
   cue phrases. If there is no evidence, the answer is `unknown`, not a guess.
3. **Extract.** Header fields by label, with the value taken from the same line or the line below.
   Line items by column position; when a column header is not recognised, the column is named from
   its contents, including by testing which columns satisfy quantity x rate = amount.
4. **Check.** Eight rules, none of which involve a model:

   | Rule | What it catches |
   |---|---|
   | `line_math` | quantity x rate does not equal the line amount |
   | `subtotal_sum` | line amounts do not add up to the subtotal |
   | `tax_math` | CGST, SGST or IGST does not match the rate |
   | `total_sum` | subtotal plus tax does not equal the total (round-off aware) |
   | `gstin_invalid` | a GSTIN fails its check character |
   | `tax_type` | IGST charged within a state, or CGST/SGST across states |
   | `duplicate` | the same number from the same seller appears twice in a batch |
   | `quote_mismatch` | an invoice bills a different rate from the quotation it refers to |

5. **Learn.** A correction is traced back to the label printed beside the corrected value. That label
   is proposed as a new alias and kept only if re-running extraction over every previously verified
   document gives a strictly better score. Learned vocabulary is a small JSON file a person can read,
   review or delete. Nothing is retrained.

## Matching bills, books and GSTR-2B

```bash
python -m fdi reconcile --bills bills/ --books purchase_register.xlsx --gstr2b gstr2b.xlsx --excel result.xlsx --tally vouchers.xml
```

Comparing the purchase register with GSTR-2B shows a difference, but not whose mistake it is. This also reads the
supplier's bill, so when two of the three agree it can say who has to act:

| Bill | Books | GSTR-2B | Result |
|---|---|---|---|
| 1,000 | 100 | 1,000 | Correct the books |
| 1,000 | 1,000 | 900 | Ask the supplier to amend the return |
| 1,000 | none | 1,000 | Book it: goes into the Tally file |
| 1,000 | 1,000 | none | Hold the credit and follow up |

- **Numbers typed differently still match.** `INV/26-27/0102`, `inv26270102` and `102` are the same invoice when the
  supplier, year and amounts agree.
- **A guess is never reported as matched.** A near miss goes to a person, unless the third document settles it.
- **The Tally file is conservative.** A bill goes in only if it passed every check and nothing in the books looks like it.
  Everything else is held back with a reason.
- **The workbook** has a summary, an action list, a ready message for each supplier, and the Tally entries.

Measured on documents with planted problems, 900 in each set, using seeds that were not used while building it:

| Test set | Fully correct with bills | Without bills | Exact lookup on GSTIN and number | Wrongly called matched | Bills sent to Tally that were already booked |
|---|---|---|---|---|---|
| One problem per document | 900 of 900 | 900 of 900 | 577 of 758 found | 0 | 0 |
| Several problems per entry | 888 of 900 | 883 of 900 | 388 of 744 found | 0 | 0 |

"Fully correct" means the right entries were joined, the result is right, and so is who has to act. Without bills, the right
answer to "whose mistake is it" is usually "check", which is what the bill adds. All 12 misses with bills were left unjoined
and marked with a pointer to the likely match. I wrote both the test data and the matcher, so treat these as an upper bound.

## Results

<!-- results:start -->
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
<!-- results:end -->

### How to read these numbers

- **Header field F1** and **line field F1** are micro-averaged over fields. A wrong value counts
  against both precision and recall; a blank counts against recall only.
- **Line items fully correct** is the strict one: a line counts only if description, HSN, quantity,
  rate, amount and GST rate are all right.
- **Documents with zero errors** is the share an accountant would not have to touch. The interval
  is a 95% Wilson interval; it is wide for scans because there are only 35 to 38 of them per set.
- **Error detection** is scored against errors deliberately planted in about a third of the
  documents, end to end, so an extraction mistake can cause a false alarm or a miss.
- **Known vendors** use labels that are in the built-in dictionary. **Unseen vendors** use titles and
  labels the dictionary has never seen ("SALES BILL", "Voucher No", "Consignee", "Bill Amount").

### What the numbers do and do not show

- Before any correction, unseen vendors score 0% on document type and on the document number. That
  is the system declining to guess, by design: every one of those documents is routed to review.
  Line items and totals are still read correctly because they are found by structure, not by label.
- After 12 corrected documents the header F1 on unseen vendors goes from 0.708 to 0.939, and after
  72 to 0.998. Known vendors do not move, which is the regression gate doing its job.
- On scans, the remaining errors are OCR errors: a dropped decimal point turns 7.5 into 75, and a
  lone digit is sometimes missed. The line arithmetic check then fires. Against the planted labels
  that is a false alarm, which is why `line_math` precision drops on scans; for the accountant it is
  the right outcome, because the misread quantity is sent to review instead of being booked.

## Limitations

- **The corpus is synthetic, and I wrote both the generator and the rules.** The known-vendor
  numbers are therefore an upper bound. Real paperwork has stamps, handwriting, merged cells,
  multi-page tables and layouts I did not think of. These results say the method works and is
  measured honestly; they do not say it will score the same on a real firm's inbox.
- The unseen vendors differ in vocabulary and titles, and reuse the same four layout families. They
  test whether new words can be learned, not whether a new kind of layout can be parsed.
- The learning curve assumes the reviewer corrects every wrong field correctly. A test covers the
  case of one mistaken correction being rejected by the gate; sustained wrong corrections are not studied.
- On scans, an ambiguous GSTIN character is settled using the check character. This can hide a real
  typo in the rare case where the typo is itself a look-alike (O for 0).
- Multi-page documents are stacked into one page model but are not part of the evaluation.
- The optional LLM assist (`src/fdi/llm.py`) is not benchmarked. Every number above is the rule engine alone.

- GSTR-2B files are read in the portal's Excel and JSON layouts, checked against published samples and not yet against a
  client's own download. Imports, ISD and e-commerce entries are counted but not reconciled.
- The Tally file follows Tally's published XML format. It has not been imported into a live TallyPrime yet, so import it
  into a test company first. It creates accounting vouchers without stock items or GST rate details.
- The three-way match was measured with digital PDFs only, not scans.

## Run it

```bash
pip install -e ".[dev]"            # add ",app" for the review screen
sudo apt-get install poppler-utils tesseract-ocr     # only needed for scans

python synth/generate.py --out data                  # build the corpus (about 30 seconds)
python evals/run_eval.py --data data                 # full evaluation (a few minutes, mostly OCR)
python evals/render_results.py                       # refresh the tables above

python -m fdi process data/test_core --excel out.xlsx
streamlit run app/review_app.py

python synth/recon.py --out data/recon               # one client's year of bills, books and GSTR-2B
python evals/recon_eval.py --data data/recon
streamlit run app/reconcile_app.py                   # month-end screen
pytest -q
```

The first two commands regenerate everything from fixed seeds, so the tables can be reproduced exactly.

## Layout

```
src/fdi/
  text.py       PDF or scan -> words, lines, segments
  classify.py   document type
  extract.py    fields, parties, line items, totals
  validate.py   the eight checks
  learn.py      correction -> alias proposal -> regression gate
  metrics.py    scoring against ground truth
  export.py     Excel workbook
  ledger.py     purchase register and GSTR-2B readers
  reconcile.py  three-way match and who has to act
  tally.py      Tally import file
  recon_export.py, workflow.py   reconciliation workbook, and the run from files to result
  llm.py        optional assist with spend caps (off by default)
  data/aliases.json   built-in label dictionary
synth/          corpus and reconciliation generators, vendor profiles
evals/          evaluation scripts and the measured results
app/            review screen and month-end screen
docs/           guide for CA firms
tests/          67 tests, including end-to-end runs on a freshly generated corpus
scripts/        secret scanner and pre-commit hook
```

## Cost and security

No API key is required and none was used for the results. The optional LLM assist is off by default,
points at a local model unless told otherwise, and enforces a per-run call cap and a monthly spend
cap before any request is sent. Details are in [SECURITY.md](SECURITY.md).

## Licence

MIT
