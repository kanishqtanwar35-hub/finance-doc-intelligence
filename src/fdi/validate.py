"""Accounting checks. Plain arithmetic and lookups: no model is involved here."""
from __future__ import annotations

import re

from .gstin import is_valid, state_code
from .schema import Document, Flag

ERROR_RULES = ["line_math", "subtotal_sum", "tax_math", "total_sum", "gstin_invalid", "tax_type",
               "duplicate", "quote_mismatch"]
TOL = 0.05


def _close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol + 1e-9


def validate(doc: Document) -> list[Flag]:
    flags: list[Flag] = []
    lines = doc.line_items

    for i, l in enumerate(lines, 1):
        if None not in (l.qty, l.rate, l.amount) and not _close(l.qty * l.rate, l.amount):
            flags.append(Flag(rule="line_math", line=i, field="amount",
                              message=f"Line {i}: {l.qty:g} x {l.rate:,.2f} = {l.qty * l.rate:,.2f}, document shows {l.amount:,.2f}"))

    amounts = [l.amount for l in lines]
    line_sum = round(sum(amounts), 2) if lines and None not in amounts else None
    if line_sum is not None and doc.subtotal is not None and not _close(line_sum, doc.subtotal):
        flags.append(Flag(rule="subtotal_sum", field="subtotal",
                          message=f"Line amounts add up to {line_sum:,.2f}, subtotal shows {doc.subtotal:,.2f}"))

    # Expected tax: per-line rates when printed, otherwise the rate on the tax label.
    base = line_sum if line_sum is not None else doc.subtotal
    taxes = {k: getattr(doc, k) for k in ("cgst", "sgst", "igst") if getattr(doc, k) is not None}
    if base is not None and taxes:
        if lines and all(l.gst_rate is not None and l.amount is not None for l in lines):
            full = sum(l.amount * l.gst_rate / 100 for l in lines)
            expected = {"igst": full, "cgst": full / 2, "sgst": full / 2}
        else:
            expected = {k: base * getattr(doc, f"{k}_rate") / 100
                        for k in taxes if getattr(doc, f"{k}_rate") is not None}
        for k, shown in taxes.items():
            if k in expected and not _close(expected[k], shown, 0.06):
                flags.append(Flag(rule="tax_math", field=k,
                                  message=f"{k.upper()} should be {expected[k]:,.2f}, document shows {shown:,.2f}"))

    if doc.subtotal is not None and doc.total is not None and taxes:
        calc = doc.subtotal + sum(taxes.values()) + (doc.round_off or 0.0)
        tol = TOL if (doc.round_off is not None or doc.total != round(doc.total)) else 0.5
        if not _close(calc, doc.total, tol):
            flags.append(Flag(rule="total_sum", field="total",
                              message=f"Subtotal plus tax is {calc:,.2f}, total shows {doc.total:,.2f}"))

    for role in ("seller", "buyer"):
        g = getattr(doc, f"{role}_gstin")
        if g and not is_valid(g):
            flags.append(Flag(rule="gstin_invalid", field=f"{role}_gstin",
                              message=f"{role.title()} GSTIN {g} fails the check-character test"))

    s, b = state_code(doc.seller_gstin), state_code(doc.buyer_gstin)
    if s and b and taxes:
        if s == b and "igst" in taxes:
            flags.append(Flag(rule="tax_type", field="igst", message="Both parties are in the same state but IGST is charged"))
        if s != b and ("cgst" in taxes or "sgst" in taxes):
            flags.append(Flag(rule="tax_type", field="cgst", message="Parties are in different states but CGST/SGST is charged"))

    for f in ("doc_number", "doc_date", "total"):
        if getattr(doc, f) is None:
            flags.append(Flag(rule="missing_field", severity="warning", field=f, message=f"{f} could not be read"))
    for f in doc.inferred:
        flags.append(Flag(rule="inferred_field", severity="warning", field=f, message=f"{f} was read without a recognised label"))
    if doc.doc_type == "unknown":
        flags.append(Flag(rule="unknown_type", severity="warning", field="doc_type", message="Document type not recognised"))
    return flags


def _key(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def validate_batch(docs: list[Document]) -> dict[int, list[Flag]]:
    """Checks that need more than one document: duplicates and quotation-to-invoice agreement."""
    out: dict[int, list[Flag]] = {}
    seen: set[tuple] = set()
    quotes: dict[tuple, Document] = {}

    def sellers(d: Document) -> list[str]:
        # GSTIN and name are both used, so a mistyped GSTIN does not hide a duplicate.
        return [k for k in (d.seller_gstin, _key(d.seller_name)) if k]

    for d in docs:
        if d.doc_type == "quotation" and d.doc_number:
            for s in sellers(d):
                quotes[(s, _key(d.doc_number))] = d
    for i, d in enumerate(docs):
        if d.doc_number:
            keys = [(d.doc_type, s, _key(d.doc_number)) for s in sellers(d)]
            if any(k in seen for k in keys):
                out.setdefault(i, []).append(Flag(rule="duplicate", field="doc_number",
                    message=f"{d.doc_number} from this seller already appears in this batch"))
            seen.update(keys)
        if d.doc_type == "invoice" and d.reference:
            q = next((quotes[(s, _key(d.reference))] for s in sellers(d) if (s, _key(d.reference)) in quotes), None)
            if q is not None:
                quoted = {_key(l.description): l.rate for l in q.line_items if l.description and l.rate is not None}
                diffs = [l for l in d.line_items if _key(l.description) in quoted and l.rate is not None
                         and not _close(l.rate, quoted[_key(l.description)])]
                if diffs:
                    l = diffs[0]
                    out.setdefault(i, []).append(Flag(rule="quote_mismatch", field="rate",
                        message=f"'{l.description}' billed at {l.rate:,.2f}, quotation {q.doc_number} says {quoted[_key(l.description)]:,.2f}"))
    return out
