"""Three-way match: the supplier's bill, the client's books and GSTR-2B.

Two lists can show that something differs. Three can usually show which one is wrong, and that
decides who has to act: the firm corrects the books, or the supplier amends the return.

Links are made from the strongest evidence to the weakest, and only when each record is the
other's single candidate. A weak link is never reported as matched: it goes to a person, unless
the third source settles it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from .ledger import TAXES, Record, number_core, number_key, supersede

SOURCES = ("bill", "books", "2b")
LABEL = {"bill": "bill", "books": "books", "2b": "GSTR-2B"}
STRONG = ("same number", "number written differently")
STATUSES = ["Matched", "Amount differs", "Details differ", "Not in GSTR-2B", "Not booked", "Booked twice", "Credit not available"]


@dataclass(eq=False)
class Group:
    """One real document and every place it was found."""
    records: dict[str, Record]
    links: dict[frozenset, str] = field(default_factory=dict)
    status: str = ""
    fix: str = ""                 # who acts: "Books", "Supplier", "Check" or ""
    action: str = ""
    notes: list[str] = field(default_factory=list)
    at_stake: float = 0.0         # tax that depends on resolving this; negative for credit notes
    maybe: list["Group"] = field(default_factory=list)  # unlinked documents that could be this one

    def get(self, source: str) -> Record | None:
        return self.records.get(source)

    @property
    def lead(self) -> Record:
        return next(self.records[s] for s in ("2b", "bill", "books") if s in self.records)


# ------------------------------------------------------------------ comparisons
def fin_year(d: date | None) -> int | None:
    return None if d is None else d.year if d.month >= 4 else d.year - 1


def _days(a: Record, b: Record) -> int | None:
    return abs((a.date - b.date).days) if a.date and b.date else None


def _same_year(a: Record, b: Record) -> bool:
    return a.date is None or b.date is None or fin_year(a.date) == fin_year(b.date)


def differences(a: Record, b: Record, tol: float) -> set[str]:
    """Amount fields that both records have and that disagree."""
    far = lambda x, y: abs(x - y) > tol + 1e-6
    out = set()
    if a.taxable is not None and b.taxable is not None and far(a.taxable, b.taxable):
        out.add("taxable")
    if a.tax is not None and b.tax is not None:
        out |= {k for k in TAXES if far(getattr(a, k) or 0.0, getattr(b, k) or 0.0)}
    if None in (a.tax, b.tax, a.taxable, b.taxable) and a.total is not None and b.total is not None and far(a.total, b.total):
        out.add("total")
    return out


def amounts_agree(a: Record, b: Record, tol: float) -> bool:
    comparable = any(getattr(a, k) is not None and getattr(b, k) is not None for k in ("tax", "taxable", "total"))
    return comparable and not differences(a, b, tol)


def one_slip(a: str, b: str) -> bool:
    """One character added, dropped or changed, or two neighbours swapped."""
    if a == b or min(len(a), len(b)) < 3 or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])
    long, short = (a, b) if len(a) > len(b) else (b, a)
    return long[i + 1:] == short[i:]


def _similar(a: str | None, b: str | None) -> bool:
    return bool(a and b) and SequenceMatcher(None, number_key(a), number_key(b)).ratio() >= 0.75


def _same_number(a: Record, b: Record) -> bool:
    """Equal once punctuation, leading zeros, the financial year or a missing prefix are ignored."""
    (pa, na), (pb, nb) = number_core(a.number), number_core(b.number)
    return bool(number_key(a.number)) and (number_key(a.number) == number_key(b.number)
                                           or bool(na) and na == nb and (pa == pb or not pa or not pb))


def _same_supplier(a: Record, b: Record) -> bool:
    if a.gstin and b.gstin and (a.gstin[2:12] == b.gstin[2:12] or one_slip(a.gstin, b.gstin)):
        return True
    return _similar(a.name, b.name)


def _rules(tol: float):
    """(name, what records must share to be compared, test), strongest evidence first."""
    by_gstin = lambda r: (r.gstin, r.kind) if r.gstin else None
    by_gstin_number = lambda r: (r.gstin, r.kind, number_key(r.number)) if r.gstin and number_key(r.number) else None
    agree = lambda a, b: amounts_agree(a, b, tol)
    near = lambda a, b: (_days(a, b) or 0) <= 3

    return [
        ("same number", by_gstin_number, _same_year),
        ("number written differently", by_gstin, lambda a, b: _same_number(a, b) and _same_year(a, b) and agree(a, b)),
        ("the GSTIN differs", lambda r: (r.kind, number_key(r.number)[-2:]) if number_key(r.number) else None,
         lambda a, b: a.gstin != b.gstin and _same_number(a, b) and _same_supplier(a, b) and agree(a, b) and near(a, b)),
        ("the number differs by one slip", by_gstin,
         lambda a, b: one_slip(number_key(a.number), number_key(b.number)) and agree(a, b) and near(a, b)),
        ("one is an invoice and the other a credit or debit note",
         lambda r: (r.gstin, number_key(r.number)) if r.gstin and number_key(r.number) else None,
         lambda a, b: a.kind != b.kind and agree(a, b) and _same_year(a, b)),
        ("the financial year differs", by_gstin_number, agree),
        ("the numbers differ but the date and amounts are the same", by_gstin, lambda a, b: _days(a, b) == 0 and agree(a, b)),
        ("the number is written differently and the amounts differ", by_gstin,
         lambda a, b: _same_number(a, b) and _same_year(a, b) and (_days(a, b) or 0) <= 31),
    ]


# ------------------------------------------------------------------ matching
def _merge_repeats(records: list[Record]) -> list[Record]:
    """Join rows that are parts of one entry, and set true repeats aside as duplicates."""
    first: dict[tuple, Record] = {}
    out = []
    for r in records:
        key = (r.gstin or number_key(r.name), r.kind, number_key(r.number), fin_year(r.date))
        if not key[0] or not key[2] or key not in first:
            first.setdefault(key, r)
            out.append(r)
            continue
        head = first[key]
        if r.voucher and head.voucher:
            parts = r.voucher == head.voucher
        else:
            parts = (head.taxable, head.tax, head.total) != (r.taxable, r.tax, r.total)
        if r.source == "books" and parts:  # one voucher shown as several rows, usually one per tax rate
            for k in ("taxable", *TAXES, "cess", "total"):
                a, b = getattr(head, k), getattr(r, k)
                if a is not None or b is not None:
                    setattr(head, k, round((a or 0) + (b or 0), 2))
            head.where += f", {r.where.rsplit(' ', 1)[-1]}"
        else:
            head.duplicates.append(r)
    return out


def reconcile(bills: list[Record] | None, books: list[Record], portal: list[Record], tolerance: float = 1.0) -> list[Group]:
    """Pass None for bills to compare only the books with GSTR-2B."""
    pools = {s: _merge_repeats(list(rs or [])) for s, rs in zip(SOURCES, (bills, books, supersede(portal)))}
    groups = {id(r): Group({s: r}) for s, rs in pools.items() for r in rs}
    owner = {k: k for k in groups}

    for name, bucket, test in _rules(tolerance):
        for s1, s2 in (("bill", "2b"), ("books", "2b"), ("bill", "books")):
            index = defaultdict(list)
            for b in pools[s2]:
                if bucket(b) is not None:
                    index[bucket(b)].append(b)
            left, right = defaultdict(set), defaultdict(set)
            for a in pools[s1]:
                for b in index[bucket(a)] if bucket(a) is not None and bucket(a) in index else ():
                    ga, gb = owner[id(a)], owner[id(b)]
                    if ga != gb and not set(groups[ga].records) & set(groups[gb].records) and test(a, b):
                        left[ga].add(gb)
                        right[gb].add(ga)
            for ga, options in left.items():
                gb = next(iter(options))
                if len(options) == 1 and len(right[gb]) == 1:
                    drop = groups.pop(gb)
                    groups[ga].records.update(drop.records)
                    groups[ga].links.update(drop.links)
                    groups[ga].links[frozenset((s1, s2))] = name
                    for r in drop.records.values():
                        owner[id(r)] = ga

    out = list(groups.values())
    _suggest(out, tolerance)
    for g in out:
        _judge(g, tolerance, bills is not None)
    return sorted(out, key=lambda g: (g.status == "Matched", -abs(g.at_stake), g.lead.name or "", g.lead.number or ""))


def _suggest(groups: list[Group], tol: float) -> None:
    """Pair up leftovers that share a supplier and either the amounts or nearly the number. These are
    not linked, only pointed out, and a bill with such a note is never sent to Tally."""
    booked = [g for g in groups if set(g.records) == {"books"}]

    def keys(r: Record) -> set:  # records that share none of these cannot pass the test below
        worth = r.taxable if r.taxable is not None else r.total
        return {k for k in (("pan", r.gstin and r.gstin[2:12]), ("number", number_core(r.number)[1] or None),
                            *(("worth", worth and round(worth / 10) + i) for i in (-1, 0, 1))) if k[1]}

    index = defaultdict(list)
    for h in groups:
        if "books" not in h.records:
            for k in {k for r in h.records.values() for k in keys(r)}:
                index[k].append(h)
    for g in booked:
        a = g.records["books"]
        for h in {id(h): h for k in keys(a) for h in index[k]}.values():
            if any((amounts_agree(a, b, tol) or _same_number(a, b) or one_slip(number_key(a.number), number_key(b.number)))
                   and _same_supplier(a, b) for b in h.records.values()):
                g.maybe.append(h)
                h.maybe.append(g)


# ------------------------------------------------------------------ what it means
def _odd_one_out(g: Group, agree) -> str | None:
    """With three records, the one that disagrees while the other two agree."""
    if len(g.records) < 3:
        return None
    bill, books, portal = (g.records[s] for s in SOURCES)
    votes = {"2b": agree(bill, books), "books": agree(bill, portal), "bill": agree(books, portal)}
    return next(s for s, v in votes.items() if v) if sum(votes.values()) == 1 else None


def _describe(g: Group, fields: set[str]) -> None:
    """Put every difference into words, with each source's value."""
    present = [s for s in SOURCES if s in g.records]

    def spell(title, value, same=lambda v: v):
        vals = {s: value(g.records[s]) for s in present}
        if len({same(v) for v in vals.values() if v not in (None, "")}) > 1 or title == "GSTIN" and len(set(vals.values())) > 1:
            g.notes.append(f"{title}: " + ", ".join(f"{LABEL[s]} {v or 'blank'}" for s, v in vals.items()))

    for f in ("taxable", *TAXES, "total"):
        if f in fields:
            vals = {s: getattr(g.records[s], f) for s in present}
            g.notes.append(f"{f.upper() if f in TAXES else 'Taxable value' if f == 'taxable' else 'Total'}: "
                           + ", ".join(f"{LABEL[s]} {v or 0:,.2f}" for s, v in vals.items()))
    spell("Number", lambda r: r.number, number_key)
    spell("GSTIN", lambda r: r.gstin)
    spell("Type", lambda r: r.kind.replace("_", " "))
    spell("Date", lambda r: r.date.strftime("%d-%b-%Y") if r.date else None)


def _judge(g: Group, tol: float, bills_given: bool) -> None:
    bill, books, portal = (g.get(s) for s in SOURCES)
    present = [s for s in SOURCES if s in g.records]
    tax = lambda r: (r.tax or 0.0) * r.sign if r else 0.0
    agree = lambda a, b: amounts_agree(a, b, tol)
    for s in present:
        g.notes += g.records[s].notes
        if s != "books" and g.records[s].duplicates:
            g.notes.append(f"Appears {1 + len(g.records[s].duplicates)} times in {'the bills folder' if s == 'bill' else 'GSTR-2B'}")
    fields = {f for i, a in enumerate(present) for b in present[i + 1:] for f in differences(g.records[a], g.records[b], tol)}
    _describe(g, fields)
    if bills_given and not bill:
        g.notes.append("No bill in the folder")
    for h in g.maybe[:3]:
        r = h.lead
        g.notes.append(f"Could be the same as {r.number or 'an entry with no number'} ({r.where}). Check before acting")
    weak = "; ".join(sorted({v for v in g.links.values() if v not in STRONG}))

    if books and books.duplicates:
        places = "; ".join([books.where] + [d.where for d in books.duplicates])
        g.status, g.fix, g.at_stake = "Booked twice", "Books", round(sum(tax(d) for d in books.duplicates), 2)
        g.action = f"Entered {1 + len(books.duplicates)} times ({places}). Confirm, then reverse the extra entry."
        return

    if books and portal:
        g.status = "Matched"
        if fields:
            odd = _odd_one_out(g, agree)
            if odd == "bill":
                g.action = "The books agree with GSTR-2B but the bill reads differently. Check the bill, or how it was read."
            else:
                g.status, g.at_stake = "Amount differs", round(tax(books) - tax(portal), 2)
                g.fix, g.action = {
                    "books": ("Books", "The bill agrees with GSTR-2B. Correct the books."),
                    "2b": ("Supplier", "The bill agrees with the books. Ask the supplier to amend the return."),
                }.get(odd, ("Check", "All three differ. Check the original bill." if bill else "Compare with the original bill to see which is right."))
        elif weak:
            odd = _odd_one_out(g, lambda a, b: (a.gstin, a.kind) == (b.gstin, b.kind) and _same_number(a, b))
            if odd == "bill":
                g.action = "The books agree with GSTR-2B but the bill reads differently. Check the bill, or how it was read."
            else:
                g.status = "Details differ"
                g.at_stake = round(tax(books) - tax(portal), 2) if books.kind != portal.kind else tax(books)
                g.fix, g.action = {
                    "books": ("Books", "The bill agrees with GSTR-2B. Correct the details in the books."),
                    "2b": ("Supplier", "The bill agrees with the books. Ask the supplier to amend the return."),
                }.get(odd, ("Check", f"Probably the same document, but {weak}. Confirm before treating it as matched."))
        if g.status == "Matched" and portal.itc_available is False:
            g.status, g.fix, g.at_stake = "Credit not available", "Books", tax(books)
            g.action = "Booked correctly, but GSTR-2B does not allow the credit. Do not claim it without checking why."
        return

    if books:
        g.status, g.fix, g.at_stake = "Not in GSTR-2B", "Supplier", tax(books)
        g.action = "Hold the credit and ask the supplier whether this was filed. Quarterly filers can appear in a later month."
        if not books.tax:
            g.fix, g.action = "Check", "No tax was booked, so there is no credit to claim unless the supplier charged tax."
        elif not books.gstin:
            g.fix, g.action = "Check", "The books have no GSTIN for this supplier. Confirm it before claiming any credit."
        elif books.kind == "credit_note":
            g.action = "This note lowers the credit, so keep it in the books. Ask the supplier whether it was filed."
        elif bills_given and not bill:
            g.fix, g.action = "Check", "There is no bill and it is not in GSTR-2B. Find the bill before anything else."
        if bill and (fields or weak):
            g.action += " The books also differ from the bill."
    else:
        g.status, g.fix = "Not booked", "Books"
        g.at_stake = tax(portal) if portal and portal.itc_available is not False else 0.0
        if bill and portal:
            g.action = "The bill agrees with GSTR-2B. Book it." if not fields and not weak \
                else "Settle the differences between the bill and GSTR-2B, then book it."
        elif portal:
            g.fix = "Check"
            g.action = "Ask the client for the bill, or check whether it was booked in an earlier period. " \
                       "If the purchase is not theirs, do not accept it on the GST portal."
        elif bill.kind == "credit_note":
            g.action = "The credit note is not booked and not yet in GSTR-2B. Book it: it lowers the credit."
        else:
            g.action = "The bill is not booked and not yet in GSTR-2B. Book it and hold the credit."
    if bill and bill.wrong_buyer:
        g.fix, g.action = "Supplier", "The bill is made out to another GSTIN. Ask the supplier for a corrected bill before claiming credit."
