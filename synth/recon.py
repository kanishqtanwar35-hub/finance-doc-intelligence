"""Generate one client's year for the three-way match: bills, purchase register and GSTR-2B.

Problems are planted with a known answer. The register is laid out like a Tally columnar export.
GSTR-2B is written in both layouts the GST portal offers. Everything here is invented.

    python synth/recon.py --out data/recon --docs 300
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import re
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

from generate import REF_LABELS_CORE, build_document, finish_totals, make_gstin, render
from profiles import BUYERS, CORE

# scenario: (share, expected status, expected "who acts" with bills, the same without bills)
SCENARIOS = {
    "clean": (38, "Matched", "", ""),
    "number_rewritten_in_books": (14, "Matched", "", ""),
    "bill_not_in_folder": (6, "Matched", "", ""),
    "books_amount_wrong": (5, "Amount differs", "Books", "Check"),
    "books_tax_head_wrong": (3, "Amount differs", "Books", "Check"),
    "supplier_amount_wrong": (4, "Amount differs", "Supplier", "Check"),
    "books_number_typo": (4, "Details differ", "Books", "Check"),
    "supplier_number_typo": (3, "Details differ", "Supplier", "Check"),
    "books_gstin_typo": (3, "Details differ", "Books", "Check"),
    "not_in_2b": (7, "Not in GSTR-2B", "Supplier", "Supplier"),
    "not_booked": (6, "Not booked", "Books", "Check"),
    "only_in_2b": (2, "Not booked", "Check", "Check"),
    "only_in_books": (2, "Not in GSTR-2B", "Check", "Supplier"),
    "booked_twice": (2, "Booked twice", "Books", "Books"),
    "credit_not_available": (1, "Credit not available", "Books", "Books"),
}


def rewrite(rng: random.Random, number: str) -> str:
    """The ways people shorten an invoice number when they key it in."""
    digits = re.findall(r"\d+", number)[-1]
    return rng.choice([
        re.sub(r"[^A-Za-z0-9]", "", number),
        number.replace("/", "-").lower(),
        number.replace("/", " / "),
        digits,
        digits.lstrip("0") or "0",
        number[:number.rindex(digits)] + (digits.lstrip("0") or "0"),
    ])


def typo(rng: random.Random, s: str, spots: list[int]) -> str:
    i = rng.choice(spots)
    return s[:i] + rng.choice([c for c in "0123456789" if c != s[i]]) + s[i + 1:]


def build(seed: int, docs: int, hard: bool = False) -> tuple[dict, list[dict]]:
    rng = random.Random(seed)
    vendors = copy.deepcopy(CORE)
    for i, p in enumerate(vendors):
        p["gstin"], p["ref"] = make_gstin(rng, p["state"]), REF_LABELS_CORE[i % 4]
    name, state, city = BUYERS[2]
    client = dict(name=name, state=state, city=city, gstin=make_gstin(rng, state))
    names, weights = list(SCENARIOS), [v[0] for v in SCENARIOS.values()]
    out, seq = [], 100

    def add(profile, doc, scenario):
        bill = {k: doc[k] for k in ("doc_number", "doc_date", "seller_name", "seller_gstin", "subtotal", "cgst", "sgst", "igst", "total")}
        bill["kind"] = doc["doc_type"]
        books, portal = dict(bill), dict(bill)
        number = bill["doc_number"]
        digit_spots = [m.start() for m in re.finditer(r"\d", number)][-3:]
        heads = [k for k in ("igst", "cgst", "sgst") if bill[k] is not None]
        if scenario == "number_rewritten_in_books":
            books["doc_number"] = rewrite(rng, number)
        elif scenario in ("books_amount_wrong", "supplier_amount_wrong"):
            side = books if scenario.startswith("books") else portal
            f = rng.choice([0.1, 0.9, 1.1, 1.5])
            for k in ["subtotal", *heads]:
                side[k] = round(side[k] * f, 2)
            side["total"] = round(side["subtotal"] + sum(side[k] for k in heads), 2)
        elif scenario == "books_tax_head_wrong":
            tax = round(sum(bill[k] for k in heads), 2)
            books.update(dict(cgst=round(tax / 2, 2), sgst=round(tax / 2, 2), igst=None) if heads == ["igst"] else dict(igst=tax, cgst=None, sgst=None))
        elif scenario == "books_number_typo":
            books["doc_number"] = typo(rng, number, digit_spots)
        elif scenario == "supplier_number_typo":
            portal["doc_number"] = typo(rng, number, digit_spots)
        elif scenario == "books_gstin_typo":
            books["seller_gstin"] = typo(rng, bill["seller_gstin"], [7, 8, 9, 10])
        if hard:  # real entries often have a second thing wrong with them
            if books["doc_number"] == number and rng.random() < 0.4:
                books["doc_number"] = rewrite(rng, number)
            if rng.random() < 0.3:  # the day it was booked, keyed in as the invoice date
                books["doc_date"] = (date.fromisoformat(bill["doc_date"]) + timedelta(days=rng.randint(1, 20))).isoformat()
            if rng.random() < 0.3:
                books["seller_name"] = books["seller_name"].split()[0].upper()
        out.append(dict(
            scenario=scenario, _doc=doc, _profile=profile,
            bill=None if scenario in ("bill_not_in_folder", "only_in_2b", "only_in_books") else bill,
            books=None if scenario in ("not_booked", "only_in_2b") else [books] * (2 if scenario == "booked_twice" else 1),
            portal=None if scenario in ("not_in_2b", "only_in_books") else dict(portal, available=scenario != "credit_not_available")))

    # A monthly charge: same supplier, same amount, consecutive numbers. One month is missing from
    # GSTR-2B and another from the books, which tempts a careless matcher to pair the two.
    for profile in vendors[:3]:
        base = build_document(rng, profile, "invoice", 1, [client])
        base["reference"] = None
        for month in range(8):
            d = copy.deepcopy(base)
            d["doc_number"] = re.sub(r"\d+$", lambda m: str(int(m[0]) + month).zfill(len(m[0])), base["doc_number"])
            d["doc_date"] = date(2026, 4 + month, 5).isoformat()
            add(profile, d, "not_in_2b" if month == 3 else "not_booked" if month == 4 else "clean")
    while len(out) < docs:
        profile = rng.choice(vendors)
        seq += rng.randint(1, 9)
        doc = build_document(rng, profile, "credit_note" if rng.random() < 0.08 else "invoice", seq, [client])
        finish_totals(doc, profile)
        add(profile, doc, rng.choices(names, weights)[0])
    return client, out


# ------------------------------------------------------------------ files
def write_register(rows: list[tuple[dict, dict]], client: dict, path: Path) -> None:
    """rows are (entry, case). Records the row number of each entry in its case."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Purchase Register"
    for line in (client["name"], client["city"], "Purchase Register", "1-Apr-26 to 30-Nov-26", None):
        ws.append([line])
    ws.append(["Date", "Particulars", "Supplier Invoice No.", "Supplier Invoice Date", "Voucher Type", "Voucher No.", "GSTIN/UIN",
               "Taxable Value", "Input CGST", "Input SGST", "Input IGST", "Gross Total"])
    for n, (b, case) in enumerate(rows, 1):
        day = date.fromisoformat(b["doc_date"])
        s = -1 if b["kind"] == "credit_note" else 1
        signed = lambda v: None if v is None else round(s * v, 2)
        number = int(b["doc_number"]) if re.fullmatch(r"[1-9]\d*", b["doc_number"]) else b["doc_number"]  # what Excel does to a bare number
        ws.append([day + timedelta(days=3), b["seller_name"], number, day, "Debit Note" if s < 0 else "Purchase", n, b["seller_gstin"],
                   signed(b["subtotal"]), signed(b["cgst"]), signed(b["sgst"]), signed(b["igst"]), signed(b["total"])])
        case.setdefault("books_rows", []).append(ws.max_row)
    ws.append([None, "Grand Total"] + [None] * 5 + [f"=SUM({c}7:{c}{ws.max_row})" for c in "HIJKL"])
    wb.save(path)


def portal_rows(cases: list[dict]) -> list[dict]:
    return sorted((dict(c["portal"], case=c) for c in cases if c["portal"]), key=lambda p: (p["seller_gstin"], p["doc_date"]))


def write_2b_json(cases: list[dict], client: dict, path: Path) -> None:
    b2b, cdnr = {}, {}
    for p in portal_rows(cases):
        note = p["kind"] == "credit_note"
        sup = (cdnr if note else b2b).setdefault(p["seller_gstin"], dict(ctin=p["seller_gstin"], trdnm=p["seller_name"].upper(), supprd="112026",
                                                                         supfildt="11-12-2026", **{"nt" if note else "inv": []}))
        d = dict(dt=date.fromisoformat(p["doc_date"]).strftime("%d-%m-%Y"), val=p["total"], txval=p["subtotal"], igst=p["igst"] or 0,
                 cgst=p["cgst"] or 0, sgst=p["sgst"] or 0, cess=0, pos=client["state"], rev="N", itcavl="Y" if p["available"] else "N",
                 rsn="" if p["available"] else "C", diffprcnt=1)
        d.update(dict(ntnum=p["doc_number"], typ="C", suptyp="R") if note else dict(inum=p["doc_number"], typ="R"))
        sup["nt" if note else "inv"].append(d)
    path.write_text(json.dumps(dict(chksum="", data=dict(gstin=client["gstin"], rtnprd="112026", version="1.0", gendt="14-12-2026",
                                                         docdata=dict(b2b=list(b2b.values()), cdnr=list(cdnr.values()))))), encoding="utf-8")


def write_2b_excel(cases: list[dict], path: Path) -> None:
    """The portal's B2B and B2B-CDNR sheets: title rows, then a header spread over two rows."""
    wb = Workbook()
    wb.active.title = "Read me"
    tail = ["GSTR-1/IFF/GSTR-5 Period", "GSTR-1/IFF/GSTR-5 Filing Date", "ITC Availability", "Reason", "Applicable % of Tax Rate", "Source", "IRN", "IRN Date"]
    taxes = ["Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)"]
    common = ["Place of supply", "Supply Attract Reverse Charge", "Taxable Value (₹)", "Tax Amount", None, None, None]
    layouts = {
        "B2B": ("Taxable inward supplies received from registered persons",
                ["GSTIN of supplier", "Trade/Legal name", "Invoice Details", None, None, None] + common + tail,
                [None, None, "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", None, None, None] + taxes + [None] * 8),
        "B2B-CDNR": ("Debit/Credit notes (Original)",
                     ["GSTIN of supplier", "Trade/Legal name", "Credit note/Debit note details", None, None, None, None] + common
                     + ["Whether ITC to be reduced (Taxpayer's Input)", "Amount declared by taxpayer for ITC reduction", None, None, None, "Remarks"] + tail,
                     [None, None, "Note number", "Note type", "Note Supply type", "Note date", "Note Value (₹)", None, None, None] + taxes + [None]
                     + taxes + [None] * 9),
    }
    for sheet, (title, top, sub) in layouts.items():
        ws = wb.create_sheet(sheet)
        for row in (["Goods and Services Tax  - GSTR-2B"], [], [], [title], top, sub):
            ws.append(row)
        for p in portal_rows(cases):
            note = p["kind"] == "credit_note"
            if note != (sheet == "B2B-CDNR"):
                continue
            details = [p["doc_number"], "Credit Note", "Regular"] if note else [p["doc_number"], "Regular"]
            ws.append([p["seller_gstin"], p["seller_name"].upper(), *details, date.fromisoformat(p["doc_date"]).strftime("%d/%m/%Y"), p["total"],
                       "Maharashtra", "No", p["subtotal"], p["igst"] or 0, p["cgst"] or 0, p["sgst"] or 0, 0] + ([None] * 6 if note else [])
                      + ["Nov'26", "11/12/2026", "Yes" if p["available"] else "No", "" if p["available"] else "Return filed post annual cut-off", "100%"])
    wb.save(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/recon")
    ap.add_argument("--docs", type=int, default=300)
    ap.add_argument("--seed", type=int, default=500)
    ap.add_argument("--hard", action="store_true", help="give many register entries a second fault")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "bills").mkdir(parents=True, exist_ok=True)
    client, cases = build(a.seed, a.docs, a.hard)
    rng = random.Random(a.seed + 1)
    entries = [(b, c) for c in cases for b in c["books"] or []]
    rng.shuffle(entries)
    write_register(entries, client, out / "purchase_register.xlsx")
    write_2b_json(cases, client, out / "gstr2b.json")
    write_2b_excel(cases, out / "gstr2b.xlsx")
    truth = []
    for i, c in enumerate(cases, 1):
        if c["bill"]:
            render(c["_doc"], c["_profile"], str(out / "bills" / f"bill-{i:04d}.pdf"))
        _, status, act, act_two_way = SCENARIOS[c["scenario"]]
        truth.append(dict(scenario=c["scenario"], status=status, who_acts=act, who_acts_without_bills=act_two_way,
                          bill=f"bill-{i:04d}.pdf" if c["bill"] else None, books_rows=c.get("books_rows", []),
                          portal=[c["portal"]["seller_gstin"], c["portal"]["doc_number"]] if c["portal"] else None))
    (out / "truth.json").write_text(json.dumps(dict(client_gstin=client["gstin"], cases=truth), indent=1), encoding="utf-8")
    print(f"{len(cases)} documents: {sum(bool(c['bill']) for c in cases)} bills, {len(entries)} register entries, {len(portal_rows(cases))} in GSTR-2B")


if __name__ == "__main__":
    main()
