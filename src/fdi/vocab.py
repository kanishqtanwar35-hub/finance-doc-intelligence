"""Label vocabulary: built-in aliases plus aliases learned from corrections."""
from __future__ import annotations

import copy
import json
import re
from importlib import resources
from pathlib import Path

DOC_TYPES = ["invoice", "quotation", "purchase_order", "credit_note"]
NESTED = {"title", "cue", "doc_number", "col"}


def normalise(text: str) -> str:
    return norm_map(text)[0]


def norm_map(text: str) -> tuple[str, list[int]]:
    """Lower-case, drop dots, collapse spaces. Returns the result and, for each
    output character, its index in the input (so a match can be cut out of the raw text)."""
    out, idx, prev_space = [], [], True
    for i, ch in enumerate(text):
        if ch in "._":
            continue
        if ch.isspace():
            if not prev_space:
                out.append(" "); idx.append(i)
            prev_space = True
            continue
        out.append(ch.lower()); idx.append(i); prev_space = False
    while out and out[-1] in " :":
        out.pop(); idx.pop()
    return "".join(out), idx


class Vocab:
    def __init__(self, learned_path: str | Path | None = None):
        with resources.files("fdi").joinpath("data/aliases.json").open() as fh:
            self.builtin = json.load(fh)
        self.learned: dict = {}
        self.learned_path = Path(learned_path) if learned_path else None
        if self.learned_path and self.learned_path.exists():
            self.learned = json.loads(self.learned_path.read_text())
        self._cache: dict = {}

    # ---- reading
    def aliases(self, kind: str, key: str | None = None) -> list[str]:
        ck = (kind, key)
        if ck not in self._cache:
            if kind in NESTED:
                vals = list(self.builtin[kind].get(key, [])) + list(self.learned.get(kind, {}).get(key, []))
            else:
                vals = list(self.builtin.get(kind, [])) + list(self.learned.get(kind, []))
            self._cache[ck] = sorted(set(vals), key=lambda a: (-len(a), a))
        return self._cache[ck]

    def lookup(self, kind: str) -> dict[str, str]:
        """alias -> key for a nested kind (e.g. column header -> column name)."""
        ck = ("lookup", kind)
        if ck not in self._cache:
            keys = set(self.builtin[kind]) | set(self.learned.get(kind, {}))
            self._cache[ck] = {a: k for k in sorted(keys) for a in self.aliases(kind, k)}
        return self._cache[ck]

    # ---- writing
    def add(self, kind: str, key: str | None, alias: str) -> bool:
        alias = normalise(alias)
        if not alias or alias in self.aliases(kind, key):
            return False
        if kind in NESTED:
            self.learned.setdefault(kind, {}).setdefault(key, []).append(alias)
        else:
            self.learned.setdefault(kind, []).append(alias)
        self._cache.clear()
        return True

    def remove(self, kind: str, key: str | None, alias: str) -> None:
        alias = normalise(alias)
        bucket = self.learned.get(kind, {}).get(key, []) if kind in NESTED else self.learned.get(kind, [])
        if alias in bucket:
            bucket.remove(alias)
        self._cache.clear()

    def snapshot(self) -> dict:
        return copy.deepcopy(self.learned)

    def restore(self, snap: dict) -> None:
        self.learned = copy.deepcopy(snap)
        self._cache.clear()

    def count_learned(self) -> int:
        n = 0
        for kind, v in self.learned.items():
            n += sum(len(x) for x in v.values()) if isinstance(v, dict) else len(v)
        return n

    def save(self, path: str | Path | None = None) -> None:
        path = Path(path) if path else self.learned_path
        if path is None:
            raise ValueError("no path to save learned aliases to")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.learned, indent=2, sort_keys=True))


_SEP = re.compile(r"^[\s:#\-.]+")


def match_label(raw: str, aliases: list[str]) -> tuple[str, str] | None:
    """If the text starts with one of the aliases, return (alias, remainder of raw text)."""
    norm, idx = norm_map(raw)
    for a in aliases:  # longest first
        if norm.startswith(a) and (len(norm) == len(a) or not norm[len(a)].isalnum()):
            rest = raw[idx[len(a)]:] if len(norm) > len(a) else ""
            return a, _SEP.sub("", rest).strip()
    return None
