"""End-to-end processing of files and folders."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .extract import extract
from .schema import Document, Flag
from .text import Page, load_page
from .validate import validate, validate_batch
from .vocab import Vocab


@dataclass
class Result:
    doc: Document
    flags: list[Flag] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return bool(self.flags)

    def errors(self) -> set[str]:
        return {f.rule for f in self.flags if f.severity == "error"}


def process_pages(pages: list[Page], vocab: Vocab) -> list[Result]:
    docs = [extract(p, vocab) for p in pages]
    results = [Result(d, validate(d)) for d in docs]
    for i, flags in validate_batch(docs).items():
        results[i].flags.extend(flags)
    return results


def process_folder(folder: str | Path, vocab: Vocab | None = None) -> list[Result]:
    vocab = vocab or Vocab()
    files = sorted(Path(folder).glob("*.pdf"))
    return process_pages([load_page(f) for f in files], vocab)
