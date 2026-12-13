# Using this in a CA firm

A guide for partners, managers and article assistants. It covers where the tool fits, how to run it
on a client's documents, and what still needs a person.

**In one line:** put a client's invoices, quotations, purchase orders and credit notes in a folder, and
get back an Excel workbook with the fields keyed in and the documents that fail a check listed with the reason.

## Where it fits

| Work in the firm | What you give it | What you get | What you still do |
|---|---|---|---|
| **Purchase and expense booking** | A month of vendor bills as PDFs | `Documents` and `Line_Items` sheets with number, date, GSTINs, taxable value, CGST/SGST/IGST, total | Choose the ledger, review flagged bills, enter them in your accounting software |
| **Input tax credit review** | Purchase invoices | Flags for invalid GSTINs, wrong tax arithmetic, and IGST charged where CGST/SGST was expected (or the reverse) | Match with GSTR-2B, decide eligibility and blocked credits |
| **Vouching in an audit** | The sample of invoices selected for testing | Recalculated line amounts, subtotal, tax and total for every document; a `Flags` sheet to attach to the working paper | Choose the sample, check existence, authorisation and cut-off, conclude |
| **Duplicate payment check** | All bills for the period in one folder | `duplicate` flag when the same seller and number appear twice | Confirm whether it was booked or paid twice |
| **Quotation against invoice** | Quotations and invoices together | `quote_mismatch` flag when the billed rate differs from the quotation the invoice refers to | Ask the client or vendor why |

## A month-end run, step by step

1. **Collect.** One folder per client per month, outside this repository. One document per PDF: a
   file with ten invoices scanned together is read as one document, so split it first.
2. **Process.**

   ```bash
   python -m fdi process "D:/Clients/ABC/2026-11" --excel "D:/Clients/ABC/2026-11.xlsx" --learned "D:/Clients/ABC/labels.json"
   ```

3. **Open the workbook.** `Summary` gives the counts, `Flags` says what is wrong in words, for example
   "Subtotal plus tax is 118,000.00, total shows 181,000.00".
4. **Review** errors first, then warnings. A blank field means the tool could not read it with
   confidence. Open the PDF and fill it in.
5. **Teach it new vendors.** When a vendor uses a label the tool does not know ("Voucher No" for
   invoice number), correct the document in the review screen. The label is kept only if it does
   not make any previously corrected document worse.

   ```bash
   pip install -e ".[app]"
   streamlit run app/review_app.py --browser.gatherUsageStats false
   ```

   The screen keeps `learned_aliases.json` and a `verified/` folder in the directory you start it from.
   To reuse what it learned in step 2, pass that file to `--learned`.
6. **Book and file** from the reviewed workbook, following your firm's usual sign-off.

### Try it without client data

```bash
pip install -e ".[dev]"
python synth/generate.py --out data --scale 0.1 --scan-share 0
python -m fdi process data/test_core --excel sample.xlsx
```

Every vendor and GSTIN in that sample is invented.

## What each flag means for you

| Flag | Usual cause | Before you act |
|---|---|---|
| `line_math`, `subtotal_sum`, `total_sum` | Vendor error, or a misread digit on a scan | Look at the PDF first. On scans, a misread digit is common |
| `tax_math` | Wrong tax amount for the rate printed | The tool does not know whether the printed rate is right for the HSN/SAC |
| `gstin_invalid` | Typing error or misread character | A pass means the format and check character are right, not that the registration is active |
| `tax_type` | IGST and CGST/SGST mixed up | The tool compares the two GSTIN state codes only. Place of supply, SEZ supplies and bill-to/ship-to cases can be correct and still be flagged |
| `duplicate` | Same bill received twice | Checked within one run only, so last month's bills must be in the same folder to be compared |
| `quote_mismatch` | Rate changed after quotation | Needs the quotation in the same run and its number printed on the invoice |

## What it does not do

- It does not reconcile with GSTR-2B, file returns, or post to Tally, Zoho Books or any other software. The output is Excel or JSON.
- It does not check that a GST rate suits the HSN/SAC, nor TDS, reverse charge, e-invoice IRN or ITC eligibility.
- It does not handle bank statements, payroll, contracts or handwritten bills.
- It does not give an audit opinion or replace professional judgement.

**Its accuracy on real client paperwork has not been measured.** The results in the README come from
synthetic documents. Before relying on it, run it on 50 to 100 bills you have already booked, compare
the workbook with your entries, and decide from that how much review it needs.

## Client confidentiality

- Reading, checks and learning run on your own computer. No document is sent anywhere unless you turn on
  the optional LLM assist and point it at a hosted service. Leave it off for client work unless the client has agreed.
- The output workbook, `learned_aliases.json` and especially `verified/` (which stores full copies of the
  text of corrected documents) hold client data. Keep them in the client's folder with the same access rules.
- Open only `verified/` files your own team created. They are Python pickle files, and a tampered one can run code.
- Never commit client documents to Git, even to a private repository.
