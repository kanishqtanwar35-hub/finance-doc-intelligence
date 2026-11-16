"""GSTIN format and check-character validation."""
from __future__ import annotations

import re

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"(?<![0-9A-Z])\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z](?![0-9A-Z])")


def check_char(first14: str) -> str:
    """Return the 15th character for the first 14 characters of a GSTIN."""
    total, factor = 0, 2
    for ch in reversed(first14):
        digit = factor * _CHARS.index(ch)
        total += digit // 36 + digit % 36
        factor = 1 if factor == 2 else 2
    return _CHARS[(36 - total % 36) % 36]


def is_valid(gstin: str | None) -> bool:
    if not gstin or not GSTIN_RE.fullmatch(gstin):
        return False
    return check_char(gstin[:14]) == gstin[14]


def state_code(gstin: str | None) -> str | None:
    return gstin[:2] if gstin and len(gstin) >= 2 and gstin[:2].isdigit() else None
