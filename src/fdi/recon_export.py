"""Reconciliation workbook: what to do, for whom, and how much tax depends on it."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment

from .export import MONEY, _style
from .reconcile import STATUSES, Group
from .tally import entries, split

ALL = ["Status", "Who acts", "Supplier", "GSTIN", "Type", "Number", "Date", "Taxable: bill", "Taxable: books", "Taxable: GSTR-2B",
       "Tax: bill", "Tax: books", "Tax: GSTR-2B", "Tax to resolve", "What to do", "Details", "Bill file", "Books entry", "GSTR-2B entry"]


def _append(ws, values) -> None:
    """Add a row. Text that starts with = came from a supplier's document and must stay text, not become a formula."""
    ws.append(list(values))
    for cell in ws[ws.max_row]:
        if cell.data_type == "f":
            cell.data_type = "s"


def _finish(ws, widths, money=(), dates=(), wrap=()) -> None:
    _style(ws, widths)
    for cols, fmt in ((money, MONEY), (dates, "DD-MMM-YYYY")):
        for c in cols:
            for cell in ws[c][1:]:
                cell.number_format = fmt
    for c in wrap:
        for cell in ws[c][1:]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def _row(g: Group) -> list:
    lead = g.lead
    bill, books, portal = (g.get(s) for s in ("bill", "books", "2b"))
    signed = lambda r, v: None if r is None or v is None else v * r.sign
    tax = lambda r: signed(r, r.tax) if r else None
    booked = tax(books)
    if books and books.duplicates:  # the register contains the extra entries, so the total must too
        booked = round((booked or 0) + sum((d.tax or 0) * d.sign for d in books.duplicates), 2)
    return [g.status, g.fix, lead.name, lead.gstin, lead.kind.replace("_", " ").capitalize(), lead.number, lead.date,
            signed(bill, bill and bill.taxable), signed(books, books and books.taxable), signed(portal, portal and portal.taxable),
            tax(bill), booked, tax(portal), g.at_stake or None, g.action, "\n".join(g.notes),
            bill.where if bill else None, books.where if books else None, portal.where if portal else None]


def follow_up(groups: list[Group]) -> list[list]:
    """One message per supplier, ready to send."""
    by: dict[str, list[Group]] = defaultdict(list)
    for g in groups:
        if g.fix == "Supplier":
            by[g.lead.gstin or g.lead.name or "?"].append(g)
    out = []
    for gs in by.values():
        lead = gs[0].lead
        lines = []
        for g in gs:
            r = g.get("books") or g.get("bill")
            what = "made out to another GSTIN" if g.get("bill") and g.get("bill").wrong_buyer else \
                "not shown in our GSTR-2B" if not g.get("2b") else \
                f"GSTR-2B shows {g.get('2b').number}, tax Rs. {g.get('2b').tax or 0:,.2f}"
            lines.append(f"- {r.number or 'no number'} dated {r.date:%d-%m-%Y}, tax Rs. {r.tax or 0:,.2f}: {what}" if r.date else
                         f"- {r.number or 'no number'}, tax Rs. {r.tax or 0:,.2f}: {what}")
        message = (f"Dear {lead.name or 'Sir or Madam'},\n\nPlease check the following document(s) you issued to us:\n" + "\n".join(lines)
                   + "\n\nKindly confirm whether they are reported in your GSTR-1, or make the correction, and let us know the filing date.")
        out.append([lead.name, lead.gstin, len(gs), round(sum(g.at_stake for g in gs), 2), message])
    return sorted(out, key=lambda r: -r[3])


def to_workbook(groups: list[Group], path: str | Path, names: dict, left_out=(), about=()) -> None:
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    todo, every = wb.create_sheet("Action_List"), wb.create_sheet("All_Documents")
    _append(todo, ["Who acts", "Status", "Supplier", "GSTIN", "Number", "Date", "Tax to resolve", "What to do", "Details", "Bill file",
                   "Books entry", "GSTR-2B entry", "Done by", "Remarks"])
    _append(every, ALL)
    for g in groups:
        r = _row(g)
        _append(every, r)
        if g.status != "Matched" or g.action:
            _append(todo, [r[1], r[0], r[2], r[3], r[5], r[6], r[13], r[14], r[15], r[16], r[17], r[18], None, None])
    _finish(every, [20, 11, 32, 18, 13, 20, 13] + [14] * 7 + [50, 50, 24, 28, 28], "HIJKLMN", "G", "OP")
    _finish(todo, [11, 20, 32, 18, 20, 13, 15, 50, 50, 24, 28, 28, 12, 24], "G", "F", "HI")

    chase = wb.create_sheet("Supplier_Follow_Up")
    _append(chase, ["Supplier", "GSTIN", "Documents", "Tax to resolve", "Message"])
    for r in follow_up(groups):
        _append(chase, r)
    _finish(chase, [32, 18, 11, 15, 90], "D", (), "E")

    ready, held = split(groups)
    tally = wb.create_sheet("Tally_Entries")
    _append(tally, ["Bill file", "Supplier", "Number", "Date", "Ledger", "Debit", "Credit", "Held back because"])
    for g in ready:
        b = g.get("bill")
        for ledger, amount in entries(b, names):
            _append(tally, [b.where, b.name, b.number, b.date, ledger, amount if amount > 0 else None, -amount if amount < 0 else None, None])
    for g, reason in held:
        b = g.get("bill")
        _append(tally, [b.where, b.name, b.number, b.date, None, None, None, reason])
    _finish(tally, [24, 32, 20, 13, 32, 15, 15, 50], "FG", "D", "H")

    if left_out:
        skipped = wb.create_sheet("Not_Included")
        _append(skipped, ["File", "Reason"])
        for r in left_out:
            _append(skipped, r)
        _finish(skipped, [32, 90])

    last = max(2, len(groups) + 1)
    col = lambda c: f"All_Documents!{c}2:{c}{last}"
    summary.append(["Result", "Documents", "Net tax to resolve"])
    for s in STATUSES:
        summary.append([s, f'=COUNTIF({col("A")},"{s}")', f'=SUMIF({col("A")},"{s}",{col("N")})'])
    summary.append([])
    summary.append(["Tax in the books", None, f"=SUM({col('L')})"])
    summary.append(["Tax in GSTR-2B", None, f"=SUM({col('M')})"])
    summary.append(["Difference", None, f"=C{summary.max_row - 1}-C{summary.max_row}"])
    summary.append([])
    for line in about:
        _append(summary, [line])
    _style(summary, [46, 12, 18])
    for cell in summary["C"][1:]:
        cell.number_format = MONEY
    wb.save(path)
