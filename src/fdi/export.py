"""Write results to an Excel workbook an accountant can filter and sign off."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .pipeline import Result

HEAD = ["File", "Type", "Number", "Date", "Reference", "Seller", "Seller GSTIN", "Buyer", "Buyer GSTIN",
        "Subtotal", "CGST", "SGST", "IGST", "Total", "Read by", "Errors", "Warnings"]
MONEY = '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00'


def _style(ws, widths):
    for c in ws[1]:
        c.font = Font(name="Arial", bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font = Font(name="Arial")


def to_excel(results: list[Result], path: str | Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Documents"
    ws.append(HEAD)
    for r in results:
        d = r.doc
        ws.append([Path(d.source).name, d.doc_type, d.doc_number, d.doc_date, d.reference, d.seller_name, d.seller_gstin,
                   d.buyer_name, d.buyer_gstin, d.subtotal, d.cgst, d.sgst, d.igst, d.total, d.extracted_by,
                   sum(f.severity == "error" for f in r.flags), sum(f.severity == "warning" for f in r.flags)])
    for row in ws.iter_rows(min_row=2, min_col=10, max_col=14):
        for c in row:
            c.number_format = MONEY
    for c in ws["D"][1:]:
        c.number_format = "DD-MMM-YYYY"
    _style(ws, [26, 15, 20, 13, 18, 34, 18, 34, 18, 15, 13, 13, 13, 15, 11, 8, 9])

    li = wb.create_sheet("Line_Items")
    li.append(["File", "Line", "Description", "HSN/SAC", "Qty", "Rate", "Amount", "GST %", "Qty x Rate", "Difference"])
    n = 1
    for r in results:
        for i, l in enumerate(r.doc.line_items, 1):
            n += 1
            li.append([Path(r.doc.source).name, i, l.description, l.hsn, l.qty, l.rate, l.amount, l.gst_rate,
                       f"=IF(AND(ISNUMBER(E{n}),ISNUMBER(F{n})),ROUND(E{n}*F{n},2),\"\")",
                       f"=IF(AND(ISNUMBER(I{n}),ISNUMBER(G{n})),ROUND(G{n}-I{n},2),\"\")"])
    for row in li.iter_rows(min_row=2, min_col=6, max_col=10):
        for c in row:
            if c.column != 8:
                c.number_format = MONEY
    _style(li, [26, 6, 46, 10, 9, 14, 15, 8, 15, 12])

    fl = wb.create_sheet("Flags")
    fl.append(["File", "Severity", "Rule", "Field", "Line", "Message"])
    for r in results:
        for f in r.flags:
            fl.append([Path(r.doc.source).name, f.severity, f.rule, f.field, f.line, f.message])
    _style(fl, [26, 10, 16, 14, 6, 90])

    sm = wb.create_sheet("Summary", 0)
    last = len(results) + 1
    sm.append(["Measure", "Value"])
    rows = [("Documents", f"=COUNTA(Documents!A2:A{last})"),
            ("Documents with at least one error", f'=COUNTIF(Documents!P2:P{last},">0")'),
            ("Documents with warnings only", f'=COUNTIFS(Documents!P2:P{last},0,Documents!Q2:Q{last},">0")'),
            ("Clean documents", f'=COUNTIFS(Documents!P2:P{last},0,Documents!Q2:Q{last},0)'),
            ("Total value of all documents", f"=SUM(Documents!N2:N{last})")]
    for r in rows:
        sm.append(list(r))
    sm["B6"].number_format = MONEY
    _style(sm, [38, 20])
    wb.save(path)
