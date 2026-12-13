"""One record type for an inward document, and readers for the purchase register and GSTR-2B.

The GSTR-2B readers follow the layouts the GST portal produces: the Excel workbook (two-row
headers, separate sheets for amendments and notes) and the JSON file (with or without per-rate
items). Purchase registers vary by firm, so their columns are found by name.
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

from .parse import parse_date
from .schema import Document

TAXES = ("igst", "cgst", "sgst")
REASONS = {"P": "Supplier state and place of supply are the same, but the recipient is in another state",
           "C": "Supplier filed the return after the annual cut-off"}


@dataclass(eq=False)
class Record:
    source: str                     # "bill", "books" or "2b"
    kind: str = "invoice"           # "invoice", "credit_note" or "debit_note", as the supplier sees it
    gstin: str | None = None
    name: str | None = None
    number: str | None = None
    date: date | None = None
    taxable: float | None = None
    igst: float | None = None
    cgst: float | None = None
    sgst: float | None = None
    cess: float | None = None
    total: float | None = None
    where: str = ""                 # file, sheet and row, so a person can find it
    voucher: str | None = None      # the firm's own voucher number (books only)
    itc_available: bool | None = None
    notes: list[str] = field(default_factory=list)
    amends: str | None = None       # number of the original document, when this is the supplier's amendment
    wrong_buyer: bool = False       # the bill is made out to a GSTIN that is not the client's
    doc: Document | None = field(default=None, repr=False)
    has_errors: bool = False        # the bill failed one of the checks in validate.py
    duplicates: list["Record"] = field(default_factory=list, repr=False)

    @property
    def tax(self) -> float | None:
        vals = [v for v in (self.igst, self.cgst, self.sgst) if v is not None]
        return round(sum(vals), 2) if vals else None

    @property
    def sign(self) -> int:
        return -1 if self.kind == "credit_note" else 1


# ------------------------------------------------------------------ cells
def text_of(v) -> str | None:
    """Cell to text. Excel turns an invoice number such as 102 into 102.0; undo that."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (datetime, date)):
        return v.strftime("%d-%m-%Y")
    return re.sub(r"\s+", " ", str(v)).strip() or None


def amount_of(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = re.sub(r"(?i)rs\.?|inr|₹|,|\s|[dc]r\.?$", "", str(v))
    neg = s.startswith(("-", "("))
    try:
        x = float(s.strip("-()"))
    except ValueError:
        return None
    return round(-x if neg else x, 2)


def date_of(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = text_of(v)
    if not s:
        return None
    got = parse_date(s)
    if got is None:  # Tally prints 1-Nov-26
        m = re.fullmatch(r"(\d{1,2})[-/. ]([A-Za-z]{3,9}|\d{1,2})[-/. ](\d{2})", s)
        got = parse_date(f"{m[1]}-{m[2]}-20{m[3]}") if m else None
    return got


def gstin_of(v) -> str | None:
    s = re.sub(r"[^0-9A-Z]", "", (text_of(v) or "").upper())
    return s if len(s) == 15 else None


def _head(v) -> str:
    return re.sub(r"[^a-z0-9%]+", " ", (text_of(v) or "").lower()).strip()


def _rows(path: Path) -> list[tuple[str, list[list]]]:
    """(sheet name, rows) for a workbook or CSV."""
    kind = path.suffix.lower()
    if kind in (".csv", ".tsv"):
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as fh:
            return [(path.stem, [list(r) for r in csv.reader(fh, delimiter="\t" if kind == ".tsv" else ",")])]
    if kind not in (".xlsx", ".xlsm"):
        raise ValueError(f"{path.name}: open this file in Excel and save it as .xlsx first")
    wb = load_workbook(path, data_only=True)
    return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]


# ------------------------------------------------------------------ purchase register
# The first name that matches wins, so the supplier's number is preferred to the firm's voucher number.
BOOK_COLUMNS = {
    "number": ["supplier invoice no", "supplier invoice number", "supplier inv no", "supplier bill no", "party invoice no",
               "vendor invoice no", "invoice no", "invoice number", "inv no", "bill no", "bill number", "document number",
               "document no", "doc no", "supplier ref", "supplier ref no", "reference no", "ref no", "reference"],
    "voucher": ["voucher no", "voucher number", "vch no", "vch number"],
    "date": ["supplier invoice date", "supplier inv date", "invoice date", "inv date", "bill date", "document date", "date",
             "voucher date", "vch date"],
    "gstin": ["gstin uin", "supplier gstin", "gstin of supplier", "party gstin", "vendor gstin", "gstin uin of supplier",
              "gstin no", "gstin", "gst no", "gst number"],
    "name": ["particulars", "party name", "supplier name", "vendor name", "name of supplier", "trade legal name", "supplier",
             "vendor", "party", "party account"],
    "type": ["voucher type", "vch type", "voucher type name", "document type", "type"],
    "taxable": ["taxable value", "taxable amount", "taxable amt", "taxable", "assessable value", "basic amount", "basic value", "value"],
    "total": ["gross total", "invoice value", "invoice amount", "invoice total", "bill amount", "total amount", "net amount",
              "grand total", "total"],
}
TAX_WORDS = {"igst": r"\bigst\b|integrated tax", "cgst": r"\bcgst\b|central tax",
             "sgst": r"\b(sgst|utgst)\b|state (ut )?tax", "cess": r"\bcess\b"}


def _book_columns(heads: list[str]) -> dict[str, list[int]]:
    cols: dict[str, list[int]] = {}
    for key, names in BOOK_COLUMNS.items():
        hit = next((heads.index(n) for n in names if n in heads), None)
        if hit is not None:
            cols[key] = [hit]
    for tax, rx in TAX_WORDS.items():  # one column per ledger is common: "Input CGST 9%", "Input CGST 14%"
        hits = [i for i, h in enumerate(heads) if re.search(rx, h) and not re.search(r"\brate\b", h)]
        if hits:
            cols[tax] = hits
    return cols


def read_books(path: str | Path) -> list[Record]:
    """Purchase register from Tally or any other software, as .xlsx or .csv."""
    path = Path(path)
    best: tuple = ([], 0, {})
    for _, rows in _rows(path):
        for i, row in enumerate(rows[:40]):
            cols = _book_columns([_head(c) for c in row])
            if len(cols) > len(best[2]):
                best = (rows, i, cols)
    rows, top, cols = best
    warn = []
    if "number" not in cols and "voucher" in cols:
        cols["number"] = cols["voucher"]
        warn.append("The register has no supplier invoice number column, so the voucher number was used")
    needs = {"supplier invoice number": "number" in cols, "supplier GSTIN or name": "gstin" in cols or "name" in cols,
             "taxable value, tax or total": any(k in cols for k in ("taxable", "total", *TAXES))}
    missing = [label for label, ok in needs.items() if not ok]
    if missing:
        raise ValueError(f"{path.name}: could not find a column for {', '.join(missing)}. Export the purchase register "
                         "with supplier invoice number, GSTIN, taxable value and tax as separate columns.")

    def cell(row, key):
        i = cols.get(key, [None])[0]
        return row[i] if i is not None and i < len(row) else None

    out: list[Record] = []
    for n, row in enumerate(rows[top + 1:], top + 2):
        name, number, gstin = text_of(cell(row, "name")), text_of(cell(row, "number")), gstin_of(cell(row, "gstin"))
        if any(re.match(r"(?i)(grand )?total\b", text_of(c) or "") for c in row[:3]):
            continue
        sums = {}
        for tax in (*TAXES, "cess"):
            vals = [amount_of(row[i]) for i in cols.get(tax, []) if i < len(row)]
            vals = [v for v in vals if v is not None]
            sums[tax] = round(sum(vals), 2) if vals else (0.0 if tax in cols else None)
        taxable, total = amount_of(cell(row, "taxable")), amount_of(cell(row, "total"))
        if not (number or gstin or name) or all(v in (None, 0.0) for v in (*sums.values(), taxable, total)):
            continue
        tax = sum(v or 0 for v in sums.values())
        if taxable is None and total is not None and any(k in cols for k in TAXES):
            taxable = round(abs(total) - abs(tax), 2)
        vtype = (text_of(cell(row, "type")) or "").lower()
        # A purchase return is a debit note in the buyer's books and a credit note from the supplier.
        signed = next((v for v in (total, taxable, tax) if v is not None), 0)
        kind = "credit_note" if "debit note" in vtype or "return" in vtype or signed < 0 else \
            "debit_note" if "credit note" in vtype else "invoice"
        pos = lambda v: None if v is None else abs(v)
        out.append(Record("books", kind, gstin, name, number, date_of(cell(row, "date")), pos(taxable), pos(sums["igst"]),
                          pos(sums["cgst"]), pos(sums["sgst"]), pos(sums["cess"]), pos(total), f"{path.name} row {n}",
                          text_of(cell(row, "voucher")), notes=list(warn)))
    return out


# ------------------------------------------------------------------ GSTR-2B
def read_gstr2b(path: str | Path) -> tuple[list[Record], dict]:
    """Records, and what the file says about itself (client GSTIN, period, sections not reconciled)."""
    path = Path(path)
    return _read_2b_json(path) if path.suffix.lower() == ".json" else _read_2b_excel(path)


def supersede(records: list[Record]) -> list[Record]:
    """Drop originals that a later amendment replaces, even when the two are in different months' files."""
    gone = {(r.gstin, r.kind, number_key(r.amends)) for r in records if r.amends}
    return [r for r in records if r.amends or (r.gstin, r.kind, number_key(r.number)) not in gone]


def _amendment(r: Record, original: str | None) -> None:
    r.amends = original or r.number
    r.notes.append(f"Supplier amended this document (original number {r.amends}): check the credit already taken on the original")


def _read_2b_json(path: Path) -> tuple[list[Record], dict]:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    while isinstance(raw, dict) and "docdata" not in raw and isinstance(raw.get("data"), dict):
        raw = raw["data"]
    docs = raw.get("docdata") if isinstance(raw, dict) else None
    if not isinstance(docs, dict):
        raise ValueError(f"{path.name}: this is not a GSTR-2B file (it has no docdata section)")
    out: list[Record] = []
    for section in ("b2b", "b2ba", "cdnr", "cdnra"):
        note = section.startswith("cdnr")
        for sup in docs.get(section) or []:
            for d in sup.get("nt" if note else "inv") or []:
                items = d.get("items") or [d]
                add = lambda k: round(sum(float(i.get(k) or 0) for i in items), 2)
                kind = ("debit_note" if d.get("typ") == "D" else "credit_note") if note else "invoice"
                r = Record("2b", kind, gstin_of(sup.get("ctin")), text_of(sup.get("trdnm")),
                           text_of(d.get("ntnum" if note else "inum")), date_of(d.get("dt")), add("txval"), add("igst"), add("cgst"),
                           add("sgst"), add("cess"), amount_of(d.get("val")), f"{path.name} {section.upper()}",
                           itc_available=d.get("itcavl") != "N")
                if d.get("itcavl") == "N":
                    r.notes.append("GSTR-2B marks this credit as not available: " + REASONS.get(d.get("rsn"), "no reason given"))
                if d.get("rev") == "Y":
                    r.notes.append("Reverse charge: the recipient pays the tax")
                if section.endswith("a"):
                    _amendment(r, text_of(d.get("ontnum" if note else "oinum")))
                out.append(r)
    others = ("isd", "isda", "impg", "impga", "impgsez", "impgseza", "ecom", "ecoma")
    return out, dict(gstin=gstin_of(raw.get("gstin")), period=raw.get("rtnprd"), not_reconciled=[k.upper() for k in others if docs.get(k)])


def _read_2b_excel(path: Path) -> tuple[list[Record], dict]:
    out: list[Record] = []
    others, found = [], False
    for sheet, rows in _rows(path):
        tag = re.sub(r"[^A-Z0-9()]", "", sheet.upper()).replace("B2BCDNR", "CDNR")
        if tag in ("ISD", "ISDA", "IMPG", "IMPGA", "IMPGSEZ", "IMPGSEZA", "ECO", "ECOA"):
            if any(amount_of(c) and not isinstance(c, str) for r in rows[6:] for c in r):
                others.append(tag)
            continue
        top = next((i for i, r in enumerate(rows[:15]) if "gstin of supplier" in [_head(c) for c in r]), None)
        if tag not in ("B2B", "B2BA", "CDNR", "CDNRA") or top is None:
            continue
        found = True
        note = tag.startswith("CDNR")
        upper = [_head(c) for c in rows[top]]
        lower = [_head(c) for c in rows[top + 1]] if top + 1 < len(rows) else []
        # The second header row names the columns under a merged heading; the first names the rest.
        heads = [lower[i] if i < len(lower) and lower[i] else h for i, h in enumerate(upper)]
        start = upper.index("gstin of supplier")  # amendment sheets put the original's details before this column
        find = lambda name: next((i for i in range(start, len(heads)) if heads[i] == name), None)
        num = "note number" if note else "invoice number"
        c = {k: find(h) for k, h in dict(gstin="gstin of supplier", name="trade legal name", number=num, kind="note type",
             date="note date" if note else "invoice date", total="note value" if note else "invoice value", rev="supply attract reverse charge",
             taxable="taxable value", igst="integrated tax", cgst="central tax", sgst="state ut tax", cess="cess", itc="itc availability",
             reason="reason").items()}
        c["old"] = heads.index(num) if num in heads[:start] else None
        if c["number"] is None or c["taxable"] is None:
            raise ValueError(f"{path.name}: sheet {sheet} does not have the columns of a GSTR-2B download")
        seen: dict[tuple, Record] = {}
        for n, row in enumerate(rows[top + 2:], top + 3):
            get = lambda k: row[c[k]] if c[k] is not None and c[k] < len(row) else None
            gstin, number, day = gstin_of(get("gstin")), text_of(get("number")), date_of(get("date"))
            if not gstin or not number:
                continue
            kind = ("debit_note" if "debit" in (text_of(get("kind")) or "").lower() else "credit_note") if note else "invoice"
            vals = {k: amount_of(get(k)) or 0.0 for k in ("taxable", *TAXES, "cess")}
            key = (gstin, kind, number, day)
            if key in seen:  # older downloads have one row per tax rate
                for k, v in vals.items():
                    setattr(seen[key], k, round(getattr(seen[key], k) + v, 2))
                continue
            available = (text_of(get("itc")) or "yes").lower() != "no"
            r = seen[key] = Record("2b", kind, gstin, text_of(get("name")), number, day, **vals, total=amount_of(get("total")),
                                   where=f"{path.name} {sheet} row {n}", itc_available=available)
            if not available:
                r.notes.append("GSTR-2B marks this credit as not available: " + (text_of(get("reason")) or "no reason given"))
            if (text_of(get("rev")) or "").lower() in ("yes", "y"):
                r.notes.append("Reverse charge: the recipient pays the tax")
            if tag.endswith("A"):
                _amendment(r, text_of(get("old")))
            out.append(r)
    if not found:
        raise ValueError(f"{path.name}: no B2B sheet found. Use the GSTR-2B Excel or JSON file exactly as downloaded from the GST portal.")
    return out, dict(gstin=None, period=None, not_reconciled=others)


# ------------------------------------------------------------------ bills read by this project
def from_results(results, client_gstin: str | None = None) -> tuple[list[Record], list[tuple[str, str]]]:
    """Inward invoices and credit notes, plus (file, reason) for every document left out."""
    out, left = [], []
    for r in results:
        d, name = r.doc, Path(r.doc.source).name
        if d.doc_type == "unknown":
            left.append((name, "Document type not recognised. Correct it in the review screen, then run again"))
        elif d.doc_type not in ("invoice", "credit_note"):
            left.append((name, f"This is a {d.doc_type.replace('_', ' ')}, not an invoice or credit note"))
        elif client_gstin and d.seller_gstin == client_gstin:
            left.append((name, "Issued by the client, so it is a sale"))
        else:
            rec = Record("bill", d.doc_type, d.seller_gstin, d.seller_name, d.doc_number, d.doc_date, d.subtotal, d.igst, d.cgst,
                         d.sgst, None, d.total, name, doc=d)
            if client_gstin and d.buyer_gstin and d.buyer_gstin != client_gstin:
                rec.wrong_buyer = True
                rec.notes.append(f"The bill is made out to {d.buyer_gstin}, which is not the client's GSTIN")
            errors = [f for f in r.flags if f.severity == "error" and f.rule != "duplicate"]
            rec.has_errors = bool(errors)
            rec.notes += [f"Bill check: {f.message}" for f in errors]
            out.append(rec)
    return out, left


# ------------------------------------------------------------------ invoice numbers
def number_key(s: str | None) -> str:
    """INV/26-27/0102 and inv-26-27-0102 are the same number."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def number_core(s: str | None) -> tuple[str, str]:
    """(letters, last run of digits without leading zeros), ignoring a financial year.
    INV/26-27/0102 gives (INV, 102)."""
    t = (s or "").upper()
    for m in re.finditer(r"(?<!\d)(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})(?!\d)", t):
        if int(m[2]) == (int(m[1]) + 1) % 100:
            t = t[:m.start()] + " " + t[m.end():]
            break
    digits = re.findall(r"\d+", t)
    return "".join(re.findall(r"[A-Z]+", t)), (digits[-1].lstrip("0") if digits else "")
