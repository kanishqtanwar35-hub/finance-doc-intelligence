"""Files in, reconciliation out. Shared by the command line and the screen."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import tally
from .gstin import is_valid
from .ledger import from_results, gstin_of, read_books, read_gstr2b
from .pipeline import process_pages
from .recon_export import to_workbook
from .reconcile import STATUSES, Group, reconcile
from .text import load_page
from .vocab import Vocab


@dataclass
class Reconciliation:
    groups: list[Group]
    names: dict                         # Tally ledger names
    left_out: list[tuple[str, str]]     # files not included, with the reason
    about: list[str]                    # things the reader should know about this run

    def __post_init__(self):
        self.ready, self.held = tally.split(self.groups)

    def counts(self) -> dict[str, int]:
        n = Counter(g.status for g in self.groups)
        return {s: n[s] for s in STATUSES}

    def save_excel(self, path) -> None:
        to_workbook(self.groups, path, self.names, self.left_out, self.about)

    def tally_xml(self, company: str | None = None) -> bytes:
        return tally.to_xml(self.ready, self.names, company)

    def ledgers_needed(self) -> list[str]:
        return tally.ledgers_needed(self.ready, self.names)


def run(books, gstr2b, bills=None, client_gstin: str | None = None, learned="learned_aliases.json", ledgers=None,
        tolerance: float = 1.0) -> Reconciliation:
    """books and gstr2b are lists of files. bills is a list of PDFs, or None to leave bills out."""
    about, left = [], []
    if client_gstin:
        given, client_gstin = client_gstin, gstin_of(client_gstin)
        if not is_valid(client_gstin):
            raise ValueError(f"{given} is not a valid GSTIN")
    portal = []
    for f in gstr2b:
        records, info = read_gstr2b(f)
        portal += records
        if info["gstin"]:
            if client_gstin and info["gstin"] != client_gstin:
                raise ValueError(f"{Path(f).name} belongs to {info['gstin']}, not {client_gstin}")
            client_gstin = info["gstin"]
        if info["not_reconciled"]:
            about.append(f"{Path(f).name} also has {', '.join(info['not_reconciled'])} entries. These are not reconciled here.")
    ledger = [r for f in books for r in read_books(f)]
    about.insert(0, f"{len(ledger)} entries read from the books and {len(portal)} from GSTR-2B.")

    inward = None
    if bills is not None:
        pages = []
        for f in bills:
            try:
                pages.append(load_page(f))
            except Exception as exc:  # one damaged file must not stop the month's work
                left.append((Path(f).name, f"Could not be read: {exc}"))
        inward, skipped = from_results(process_pages(pages, Vocab(learned)), client_gstin)
        left += skipped
        about.append(f"{len(inward)} of {len(bills)} files in the bills folder are purchase bills or credit notes. "
                     f"{len(left)} were not included." if left else f"{len(inward)} bills read.")
        if not client_gstin:
            about.append("The client's GSTIN was not given, so bills made out to someone else were not checked.")
    return Reconciliation(reconcile(inward, ledger, portal, tolerance), tally.load_ledgers(ledgers, ledger), left, about)
