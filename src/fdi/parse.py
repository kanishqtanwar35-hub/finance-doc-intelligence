"""Parsers for the value types found on accounting documents."""
from __future__ import annotations

import re
from datetime import date, datetime

_MONEY = re.compile(r"(?<![\w.])-?\(?\d[\d,]*(?:\.\d+)?\)?(?![\w%])")
_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\b"), "dmy"),
    (re.compile(r"\b(\d{1,2})[\s\-]([A-Za-z]{3,9})[\s\-,]+(\d{4})\b"), "dMy"),
    (re.compile(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b"), "Mdy"),
]
_MONTHS = {m[:3]: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}


def parse_money(text: str | None) -> float | None:
    """Last amount in the text. Handles Indian and western grouping and currency prefixes."""
    if not text:
        return None
    hits = _MONEY.findall(text.replace("Rs.", " ").replace("INR", " ").replace("/-", " "))
    if not hits:
        return None
    raw = hits[-1]
    neg = raw.startswith("-") or raw.startswith("(")
    try:
        val = float(raw.strip("-()").replace(",", ""))
    except ValueError:
        return None
    return -val if neg else val


def parse_number(text: str | None) -> float | None:
    """First number in the text (used for quantities such as '10 Nos')."""
    if not text:
        return None
    m = _NUM.search(text)
    if not m:
        return None
    try:
        return float(m.group().replace(",", ""))
    except ValueError:
        return None


def parse_percent(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    return float(m.group(1)) if m else None


def parse_date(text: str | None) -> date | None:
    if not text:
        return None
    for rx, kind in _DATE_PATTERNS:
        m = rx.search(text)
        if not m:
            continue
        a, b, c = m.groups()
        try:
            if kind == "ymd":
                return date(int(a), int(b), int(c))
            if kind == "dmy":
                return date(int(c), int(b), int(a))
            if kind == "dMy":
                return date(int(c), _MONTHS[b[:3].lower()], int(a))
            return date(int(c), _MONTHS[a[:3].lower()], int(b))
        except (KeyError, ValueError):
            continue
    return None


def looks_numeric(text: str) -> bool:
    """True for cells such as '1,225.25', '10 Nos', '18%'."""
    t = text.strip()
    return bool(re.fullmatch(r"(?:Rs\.?|INR)?\s*-?\(?\d[\d,]*(?:\.\d+)?\)?\s*(?:%|[A-Za-z]{1,4}\.?)?", t))
