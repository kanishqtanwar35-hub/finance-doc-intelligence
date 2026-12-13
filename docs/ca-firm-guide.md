# Using this in a CA firm

A guide for partners, managers and article assistants. It covers where the tool fits, how to run it
on a client's documents, and what still needs a person.

**In one line:** put a client's invoices, quotations, purchase orders and credit notes in a folder, and
get back an Excel workbook with the fields keyed in and the documents that fail a check listed with the reason.
Add the purchase register and GSTR-2B, and it matches all three and says who has to fix each difference.

## The problems it solves

| Pain point in the office | What the tool does about it | How far it goes |
|---|---|---|
| Staff key in the same fields from hundreds of bills every month | Reads number, date, parties, GSTINs, line items, tax and total into Excel | Writes a Tally import file for checked bills. You review and import it |
| Every vendor calls the same thing by a different name | Learns a vendor's label from one correction and keeps it only if nothing else gets worse | Learns words, not entirely new page layouts |
| A wrong total or tax amount gets booked because nobody re-added the bill | Recalculates every line, subtotal, tax and total | Covers every document, not a sample |
| Credit is put at risk by a wrong GSTIN or the wrong type of tax | Tests the GSTIN check character and compares state codes | Does not check whether the registration is active |
| Matching GSTR-2B takes hours, and then someone has to work out whose mistake each difference is | Compares the bill, the books and GSTR-2B. When two agree, it names the third | Needs the bill to settle most differences |
| Suppliers have to be chased one by one | Writes one message per supplier, listing every document | You send it |
| The same bill arrives by email and on paper, and is paid twice | Flags the same seller and number within a run | Only compares documents in the same run |
| A vendor bills more than they quoted | Compares each billed rate with the quotation | Needs both documents in the run |
| Software guesses, and the mistake is found at year end | Leaves the field blank and sends it to review | You will see more blanks with new vendors, until it learns |
| Client papers should not be uploaded to someone else's server | Runs on the office computer | See [Client confidentiality](#client-confidentiality) |

### What that looks like

The sample in this repository has 20 invented documents. The tool passes 13 and stops 7:

| Document | What it reports |
|---|---|
| Invoice | 'Network Switch 24 Port Gigabit' billed at 7,514.00, quotation 2026-27/QT/145 says 6,660.00 |
| Invoice | INV-2026-0139 from this seller already appears in this batch |
| Invoice | Subtotal plus tax is 38,037.30, total shows 34,761.30 |
| Four others | Subtotal plus tax does not equal the total |

The reviewer opens seven documents knowing what to look for, instead of re-adding twenty.
To see it yourself, follow [Try it without client data](#try-it-without-client-data).

## Where it fits

| Work in the firm | What you give it | What you get | What you still do |
|---|---|---|---|
| **Purchase and expense booking** | A month of vendor bills as PDFs | `Documents` and `Line_Items` sheets with number, date, GSTINs, taxable value, CGST/SGST/IGST, total | Choose the ledger, review flagged bills, enter them in your accounting software |
| **Monthly GSTR-2B reconciliation** | Bills, purchase register and GSTR-2B | Action list with the tax at stake, who has to act, and a message for each supplier | Decide eligibility and blocked credits, act on the GST portal, file |
| **Input tax credit review** | Purchase invoices | Flags for invalid GSTINs, wrong tax arithmetic, and IGST charged where CGST/SGST was expected (or the reverse) | Decide eligibility and blocked credits |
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

## Matching with GSTR-2B

### What you need

1. **Purchase register** as .xlsx or .csv, with supplier invoice number, GSTIN, taxable value and tax in separate columns.
   From Tally, use the columnar purchase register. The columns can be in any order.
2. **GSTR-2B** exactly as downloaded from the GST portal, Excel or JSON. You can give several months at once.
3. **The bills** as PDFs. Optional, but without them the tool can often only say that two figures differ, not which is wrong.

Use the register and GSTR-2B for the year to date, not one month. A supplier who files late appears in a later GSTR-2B, and with
one month alone that looks like a missing entry.

### On screen

```bash
pip install -e ".[app]"
streamlit run app/reconcile_app.py --browser.gatherUsageStats false
```

### From the command line

```bash
python -m fdi reconcile --bills "D:/Clients/ABC/bills" --books "D:/Clients/ABC/register.xlsx" --gstr2b "D:/Clients/ABC/2b-oct.xlsx" "D:/Clients/ABC/2b-nov.xlsx" --client-gstin 27AAPFU0939F1ZV --excel "D:/Clients/ABC/result.xlsx" --tally "D:/Clients/ABC/vouchers.xml"
```

### What each result means

| Result | Who usually acts | What to do |
|---|---|---|
| Matched | Nobody | If a note says the bill reads differently, look at the bill |
| Amount differs | Books or supplier | The bill decides. If all three differ, check the original |
| Details differ | Books or supplier | A number, GSTIN or document type was entered wrongly |
| Not in GSTR-2B | Supplier | Hold the credit and follow up. A credit note stays booked, because it lowers the credit |
| Not booked | Books | Book it. If there is no bill, ask the client before accepting it on the GST portal |
| Booked twice | Books | Reverse the extra entry |
| Credit not available | Books | GSTR-2B itself blocks this credit. Check why before claiming |

### Importing into Tally

The file holds only bills that are not booked, passed every check, and do not resemble anything already in the register.
The `Tally_Entries` sheet shows each entry, and the reason for every bill held back.

1. **Take a backup, and import into a test company first.** This file has not yet been tried in a live TallyPrime.
2. Create any ledgers the tool lists. Names must match exactly. Supplier names are taken from your register when the GSTIN is there.
3. If your ledger names differ from `Purchase`, `Input CGST`, `Input SGST`, `Input IGST` and `Round Off`, put them in a file
   and add `--ledgers ledgers.json`:

   ```json
   {"purchase": "Purchase @18%", "cgst": "CGST Input", "sgst": "SGST Input", "igst": "IGST Input",
    "parties": {"27AAPFU0939F1ZV": "Asha Traders (Pune)"}}
   ```

4. Import the file in Tally as vouchers, then check the day book against the `Tally_Entries` sheet.

Every bill goes to one purchase ledger, so move expenses to the right ledger after importing. Credit notes are never exported.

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

- It does not file returns or act on the GST portal. It writes an import file for Tally only, and a person has to import it.
- It does not reconcile imports, ISD or e-commerce entries in GSTR-2B. It tells you when there are any.
- It does not check that a GST rate suits the HSN/SAC, nor TDS, reverse charge, e-invoice IRN or ITC eligibility.
- It does not handle bank statements, payroll, contracts or handwritten bills.
- It does not give an audit opinion or replace professional judgement.

**Its accuracy on real client paperwork has not been measured.** The results in the README come from
synthetic documents. Before relying on it, run it on 50 to 100 bills you have already booked, compare
the workbook with your entries, and decide from that how much review it needs.

## Client confidentiality

- Reading, checks and learning run on your own computer. No document is sent anywhere unless you turn on
  the optional LLM assist and point it at a hosted service. Leave it off for client work unless the client has agreed.
- The output workbooks, the Tally file, `learned_aliases.json` and especially `verified/` (which stores full copies of the
  text of corrected documents) hold client data. Keep them in the client's folder with the same access rules.
- Open only `verified/` files your own team created. They are Python pickle files, and a tampered one can run code.
- Never commit client documents to Git, even to a private repository.
