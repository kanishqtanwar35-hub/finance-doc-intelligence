"""Purchase vouchers for Tally, as an XML import file.

Only bills that are not booked yet and have passed every check are written. Everything else is
held back with a reason, so a doubtful bill never reaches the books through this file.

Sign convention (from Tally's sample XML): a debit has ISDEEMEDPOSITIVE Yes and a negative
amount, a credit has No and a positive amount, and the two sides must add up to zero.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .ledger import Record, gstin_of
from .reconcile import Group

DEFAULT_LEDGERS = {"purchase": "Purchase", "cgst": "Input CGST", "sgst": "Input SGST", "igst": "Input IGST",
                   "round_off": "Round Off", "voucher_type": "Purchase", "parties": {}}
MAX_ROUND_OFF = 1.0


def load_ledgers(path: str | Path | None, books: list[Record] = ()) -> dict:
    """Ledger names: the defaults, then supplier names as the books spell them, then the firm's own file."""
    names = {**DEFAULT_LEDGERS, "parties": {}}
    for r in books:
        if r.gstin and r.name:
            names["parties"].setdefault(r.gstin, r.name)
    if path:
        own = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        unknown = set(own) - set(DEFAULT_LEDGERS)
        if unknown:
            raise ValueError(f"{Path(path).name}: unknown entries {', '.join(sorted(unknown))}. Use: {', '.join(DEFAULT_LEDGERS)}")
        names["parties"].update({gstin_of(k) or k: v for k, v in own.pop("parties", {}).items()})
        names.update(own)
    return names


def why_held(g: Group) -> str | None:
    """Reason this unbooked bill should not go to Tally yet, or None if it can."""
    b = g.get("bill")
    if b.kind != "invoice":
        return "Credit note: enter it by hand against the original bill"
    missing = [label for label, v in (("number", b.number), ("date", b.date), ("supplier GSTIN", b.gstin), ("supplier name", b.name),
                                      ("taxable value", b.taxable), ("total", b.total)) if v is None]
    if missing:
        return "Could not read: " + ", ".join(missing)
    if g.maybe:
        return f"May already be booked: see {g.maybe[0].lead.where}"
    if b.wrong_buyer:
        return "Made out to another GSTIN"
    if b.has_errors:
        return next(n for n in b.notes if n.startswith("Bill check"))
    if b.doc is not None and b.doc.inferred and not g.get("2b"):
        return "Read without a recognised label: " + ", ".join(b.doc.inferred) + ". Confirm in the review screen"
    if g.get("2b") and not g.action.endswith("Book it."):
        return "Differs from GSTR-2B"
    if abs(b.total - b.taxable - (b.tax or 0.0)) > MAX_ROUND_OFF:
        return "Taxable value plus tax does not equal the total"
    return None


def split(groups: list[Group]) -> tuple[list[Group], list[tuple[Group, str]]]:
    """(bills ready for Tally, bills held back with the reason)."""
    ready, held = [], []
    for g in groups:
        if g.status == "Not booked" and g.get("bill"):
            reason = why_held(g)
            held.append((g, reason)) if reason else ready.append(g)
    return ready, held


def entries(b: Record, names: dict) -> list[tuple[str, float]]:
    """(ledger, amount) with debits positive. Adds up to zero."""
    out = [(names["purchase"], b.taxable)] + [(names[k], getattr(b, k)) for k in ("cgst", "sgst", "igst") if getattr(b, k)]
    rounding = round(b.total - sum(v for _, v in out), 2)
    if rounding:
        out.append((names["round_off"], rounding))
    return out + [(names["parties"].get(b.gstin, b.name), -b.total)]


def _clean(v: str) -> str:
    return re.sub(r"[^\t\n\r\x20-퟿-�\U00010000-\U0010FFFF]", "", v)  # characters XML does not allow


def to_xml(groups: list[Group], names: dict, company: str | None = None) -> bytes:
    def add(parent, tag, text=None, **attrs):
        el = ET.SubElement(parent, tag, attrs)
        el.text = None if text is None else _clean(str(text))
        return el

    root = ET.Element("ENVELOPE")
    head = add(root, "HEADER")
    for tag, text in (("VERSION", "1"), ("TALLYREQUEST", "Import"), ("TYPE", "Data"), ("ID", "Vouchers")):
        add(head, tag, text)
    body = add(root, "BODY")
    desc = add(body, "DESC")
    if company:
        add(add(desc, "STATICVARIABLES"), "SVCURRENTCOMPANY", company)
    data = add(body, "DATA")
    for g in groups:
        b = g.get("bill")
        rows = entries(b, names)
        party = rows[-1][0]
        v = add(add(data, "TALLYMESSAGE"), "VOUCHER", VCHTYPE=names["voucher_type"], ACTION="Create", OBJVIEW="Accounting Voucher View")
        day = b.date.strftime("%Y%m%d")
        for tag, text in (("DATE", day), ("VOUCHERTYPENAME", names["voucher_type"]), ("REFERENCE", b.number), ("REFERENCEDATE", day),
                          ("PARTYLEDGERNAME", party), ("PARTYGSTIN", b.gstin), ("PERSISTEDVIEW", "Accounting Voucher View"), ("ISINVOICE", "No"),
                          ("NARRATION", f"Bill {b.number} from file {b.where}")):
            add(v, tag, text)
        for ledger, amount in rows:
            e = add(v, "ALLLEDGERENTRIES.LIST")
            add(e, "LEDGERNAME", ledger)
            add(e, "ISDEEMEDPOSITIVE", "Yes" if amount > 0 else "No")
            add(e, "ISPARTYLEDGER", "Yes" if ledger == party else "No")
            add(e, "AMOUNT", f"{-amount:.2f}")
            if ledger == party:
                bill = add(e, "BILLALLOCATIONS.LIST")
                add(bill, "NAME", b.number)
                add(bill, "BILLTYPE", "New Ref")
                add(bill, "AMOUNT", f"{-amount:.2f}")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def ledgers_needed(groups: list[Group], names: dict) -> list[str]:
    return sorted({ledger for g in groups for ledger, _ in entries(g.get("bill"), names)})
