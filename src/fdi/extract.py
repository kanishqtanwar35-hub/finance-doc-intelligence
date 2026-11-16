"""Rule-based extraction of header fields, parties, line items and totals."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import permutations

from .classify import classify
from .gstin import GSTIN_RE, is_valid
from .parse import looks_numeric, parse_date, parse_money, parse_number, parse_percent
from .schema import Document, LineItem
from .text import Line, Page, Seg
from .vocab import DOC_TYPES, Vocab, match_label, normalise

_DIGIT_FIX = str.maketrans("OQDIlSBZG", "000115826")
_ALPHA_FIX = str.maketrans("015826", "OISBZG")
_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9A-Za-z]{15,16}(?![0-9A-Za-z])")
_CONFUSABLE = {"0": "O", "O": "0", "1": "I", "I": "1", "5": "S", "S": "5", "8": "B", "B": "8", "2": "Z", "Z": "2", "6": "G", "G": "6"}
_PLAIN_DATE = re.compile(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{2,4}")


@dataclass
class Col:
    key: str | None
    x0: float
    x1: float
    header: str = ""


@dataclass
class Table:
    header_line: int
    end_line: int
    cols: list[Col]
    rows: list[dict] = field(default_factory=list)  # col index -> cell text


# ------------------------------------------------------------------ GSTIN
def _fix_classes(t: str) -> str:
    return (t[0:2].translate(_DIGIT_FIX) + t[2:7].translate(_ALPHA_FIX) + t[7:11].translate(_DIGIT_FIX)
            + t[11].translate(_ALPHA_FIX) + t[12] + ("Z" if t[13] in "Z2" else t[13]) + t[14])


def find_gstin(text: str, ocr: bool = False) -> str | None:
    """GSTIN in the text. On scans, look-alike characters are repaired by position
    (O/0, I/1, S/5 ...), one stray inserted character is dropped, and an ambiguous
    character is settled by the check character when exactly one reading passes."""
    m = GSTIN_RE.search(text.upper())
    if m and not ocr:
        return m.group()
    found = m.group() if m else None
    if found is None:
        cands = []
        for tok in _TOKEN.findall(text):
            t = tok.upper()
            variants = [t] if len(t) == 15 else [t[:i] + t[i + 1:] for i in range(16)]
            cands += [f for f in map(_fix_classes, variants) if GSTIN_RE.fullmatch(f)]
        if not cands:
            return None
        found = next((c for c in cands if is_valid(c)), cands[0])
    if ocr and not is_valid(found):
        fixes = []
        for pos in (12, 14):
            swap = _CONFUSABLE.get(found[pos])
            if swap:
                alt = found[:pos] + swap + found[pos + 1:]
                if is_valid(alt):
                    fixes.append(alt)
        if len(fixes) == 1:
            return fixes[0]
    return found


# ------------------------------------------------------------------ table
def _header_cols(line: Line, lookup: dict[str, str]) -> list[Col]:
    words = [w for seg in line.segs for w in seg.words]
    cols, i, pending = [], 0, []

    def flush():
        if pending:
            cols.append(Col(None, pending[0].x0, pending[-1].x1, " ".join(w.text for w in pending)))
            pending.clear()

    while i < len(words):
        hit = None
        for j in range(min(len(words), i + 4), i, -1):
            chunk = words[i:j]
            if any(b.x0 - a.x1 > 14 for a, b in zip(chunk, chunk[1:])):
                continue
            phrase = normalise(" ".join(w.text for w in chunk))
            if phrase in lookup:
                hit = (lookup[phrase], j)
                break
        if hit:
            flush()
            cols.append(Col(hit[0], words[i].x0, words[hit[1] - 1].x1, " ".join(w.text for w in words[i:hit[1]])))
            i = hit[1]
        else:
            if pending and words[i].x0 - pending[-1].x1 > 9:
                flush()
            pending.append(words[i])
            i += 1
    flush()
    seen = set()
    for c in cols:  # a key may head only one column
        if c.key in seen:
            c.key = None
        elif c.key:
            seen.add(c.key)
    return cols


def _assign(line: Line, cols: list[Col]) -> dict[int, str]:
    cells: dict[int, str] = {}
    for seg in line.segs:
        dist = [min(abs(seg.x0 - c.x0), abs(seg.x1 - c.x1)) for c in cols]
        k = min(range(len(cols)), key=lambda i: dist[i])
        if dist[k] <= 45:
            cells[k] = (cells[k] + " " + seg.text) if k in cells else seg.text
    return cells


def _is_row(line: Line) -> bool:
    numeric = [s for s in line.segs if looks_numeric(s.text)]
    return len(line.segs) >= 3 and len(numeric) >= 2


def find_table(page: Page, vocab: Vocab) -> Table | None:
    lookup = vocab.lookup("col")
    lines = page.lines
    header, cols = None, []
    for i, ln in enumerate(lines):
        cand = _header_cols(ln, lookup)
        keys = {c.key for c in cand if c.key}
        if len(keys) >= 3 and len(keys & {"qty", "rate", "amount"}) >= 2:
            header, cols = i, cand
            break
    if header is None:  # structural fallback: the line just above the first row-like line
        for i, ln in enumerate(lines[1:], 1):
            if _is_row(ln) and len(lines[i - 1].segs) >= 3 and not _is_row(lines[i - 1]):
                header = i - 1
                cols = [Col(None, s.x0, s.x1, s.text) for s in lines[i - 1].segs]
                break
    if header is None:
        return None
    table = Table(header, len(lines), cols)
    desc_x = next((c.x0 for c in cols if c.key == "description"), None)
    row_lines: list[int] = []
    for i in range(header + 1, len(lines)):
        ln = lines[i]
        if _is_row(ln):
            table.rows.append(_assign(ln, cols)); row_lines.append(i)
            if desc_x is None:  # unnamed header: the description is the longest text cell of the first row
                texts = [s for s in ln.segs if not looks_numeric(s.text)]
                desc_x = max(texts, key=lambda s: len(s.text)).x0 if texts else None
            continue
        gap = ln.top - lines[i - 1].bottom
        cont = (table.rows and len(ln.segs) == 1 and gap < 9 and desc_x is not None
                and abs(ln.segs[0].x0 - desc_x) < 14)
        if cont:
            table.rows[-1]["_more"] = (table.rows[-1].get("_more", "") + " " + ln.segs[0].text).strip()
            continue
        table.end_line = i
        break
    _infer_columns(table)
    return table


def _infer_columns(table: Table) -> None:
    """Name columns whose header was not recognised from what their cells contain."""
    cols, rows = table.cols, table.rows
    if not rows:
        return
    assigned = {c.key for c in cols if c.key}
    unknown = [i for i, c in enumerate(cols) if c.key is None]
    numeric_unknown = []
    for i in unknown:
        vals = [r[i] for r in rows if i in r]
        if not vals:
            continue
        if all(re.fullmatch(r"\d+(\.\d+)?\s*%", v.strip()) for v in vals):
            if "gst_rate" not in assigned:
                cols[i].key = "gst_rate"; assigned.add("gst_rate")
        elif all(looks_numeric(v) for v in vals):
            nums = [parse_number(v) for v in vals]
            plain = all(re.fullmatch(r"\d{4,8}", v.strip()) for v in vals)
            if plain and "hsn" not in assigned:
                cols[i].key = "hsn"; assigned.add("hsn")
            elif nums == [float(n) for n in range(1, len(nums) + 1)] and "sno" not in assigned and i == unknown[0]:
                cols[i].key = "sno"; assigned.add("sno")
            else:
                numeric_unknown.append(i)
        elif "description" not in assigned:
            cols[i].key = "description"; assigned.add("description")
    missing = [k for k in ("qty", "rate", "amount") if k not in assigned]
    if not missing or len(numeric_unknown) < len(missing):
        return
    known = {c.key: i for i, c in enumerate(cols) if c.key in ("qty", "rate", "amount")}

    def score(perm):
        idx = dict(known); idx.update(dict(zip(missing, perm)))
        ok = 0
        for r in rows:
            q, p, a = parse_number(r.get(idx["qty"])), parse_money(r.get(idx["rate"])), parse_money(r.get(idx["amount"]))
            if None not in (q, p, a) and abs(q * p - a) <= 0.05 + 0.0005 * abs(a):
                ok += 1
        in_order = all(idx[x] < idx[y] for x, y in (("qty", "rate"), ("rate", "amount")))
        return (ok, in_order)

    best = max(permutations(numeric_unknown, len(missing)), key=score)
    for k, i in zip(missing, best):
        cols[i].key = k


def _line_items(table: Table) -> list[LineItem]:
    idx = {c.key: i for i, c in enumerate(table.cols) if c.key}
    items = []
    for r in table.rows:
        g = lambda k: r.get(idx[k]) if k in idx else None
        desc = g("description")
        if desc and r.get("_more"):
            desc = f"{desc} {r['_more']}"
        hsn = re.sub(r"\D", "", g("hsn") or "") or None
        gst = g("gst_rate")
        items.append(LineItem(
            description=desc.strip() if desc else None, hsn=hsn, qty=parse_number(g("qty")),
            rate=parse_money(g("rate")), amount=parse_money(g("amount")),
            gst_rate=(parse_percent(gst) if gst and "%" in gst else parse_number(gst)) if gst else None))
    return items


# ------------------------------------------------------------------ header fields
def _below(lines: list[Line], li: int, seg: Seg) -> Seg | None:
    for ln in lines[li + 1: li + 3]:
        if ln.top - seg.bottom > 2.4 * seg.size:
            break
        for s in ln.segs:
            if abs(s.x0 - seg.x0) <= 12:
                return s
    return None


def _labelled(lines: list[Line], aliases: list[str], parser):
    """First label hit whose value parses. Value may follow on the same line or sit below."""
    for li, ln in enumerate(lines):
        for si, seg in enumerate(ln.segs):
            m = match_label(seg.text, aliases)
            if not m:
                continue
            cands = [m[1]] if m[1] else []
            if si + 1 < len(ln.segs):
                cands.append(ln.segs[si + 1].text)
            b = _below(lines, li, seg)
            if b is not None:
                cands.append(b.text)
            for c in cands:
                v = parser(c)
                if v is not None:
                    return v
    return None


def _doc_number(text: str) -> str | None:
    v = re.split(r"\s{2,}", text.strip())[0].strip(" :;,.")
    v = re.sub(r"\s*([/\-])\s*", r"\1", v)
    if not (3 <= len(v) <= 30) or not re.search(r"\d", v) or " " in v:
        return None
    if _PLAIN_DATE.fullmatch(v) or GSTIN_RE.fullmatch(v.upper()):
        return None
    return v


# ------------------------------------------------------------------ parties
def _aligned(a: Seg, b: Seg, tol: float) -> bool:
    return abs(a.x0 - b.x0) <= tol or abs(a.x1 - b.x1) <= tol or abs(a.cx - b.cx) <= tol


def _block_top(lines: list[Line], li: int, seg: Seg, tol: float, titles: set[str]) -> tuple[int, Seg]:
    """Walk up from a segment through the lines stacked above it in the same block."""
    cur_li, cur = li, seg
    for j in range(li - 1, -1, -1):
        if cur.top - lines[j].bottom > 1.3 * cur.size:
            break
        nxt = next((s for s in lines[j].segs if _aligned(s, cur, tol)), None)
        if nxt is not None and normalise(nxt.text) in titles:
            break
        if nxt is None:
            if lines[j].bottom > cur.top - 2:  # same visual row, different column
                continue
            break
        cur_li, cur = j, nxt
    return cur_li, cur


def _parties(page: Page, lines: list[Line], vocab: Vocab, doc_type: str) -> dict:
    ocr = page.source == "ocr"
    tol = 9 if ocr else 4
    gst = []  # (line index, seg, gstin)
    for li, ln in enumerate(lines):
        for seg in ln.segs:
            g = find_gstin(seg.text, ocr)
            if g:
                gst.append((li, seg, g))
    found: dict[str, dict] = {}
    claimed: set[int] = set()
    titles = {a for t in DOC_TYPES for a in vocab.aliases("title", t)}
    for role in ("buyer", "seller"):
        aliases = vocab.aliases(role)
        for li, ln in enumerate(lines):
            for seg in ln.segs:
                m = match_label(seg.text, aliases)
                if not m or role in found:
                    continue
                norm_len = len(normalise(seg.text))
                if m[1] and ":" not in seg.text[: len(seg.text) - len(m[1])]:
                    continue  # "To be delivered ..." is not a party label
                name = m[1] or None
                if name is None:
                    b = _below(lines, li, seg)
                    name = b.text if b is not None else None
                if name is None or find_gstin(name) or norm_len > 60:
                    continue
                gid = next((k for k, (gl, gs, _) in enumerate(gst)
                            if k not in claimed and li <= gl <= li + 6 and abs(gs.x0 - seg.x0) <= max(tol, 12)), None)
                found[role] = dict(name=name.strip(" :"), gstin=gst[gid][2] if gid is not None else None)
                if gid is not None:
                    claimed.add(gid)
    blocks = []
    for k, (gl, gs, g) in enumerate(gst):
        if k in claimed:
            continue
        tli, top = _block_top(lines, gl, gs, tol, titles)
        name = top.text
        if top is gs:
            name = None
        elif name.rstrip().endswith(":") and tli + 1 <= gl:  # unknown label on its own line
            nxt = next((s for s in lines[tli + 1].segs if _aligned(s, top, tol)), None)
            name = nxt.text if nxt is not None and nxt is not gs else None
        elif ":" in name and len(name.split(":")[0].split()) <= 3:
            name = name.split(":", 1)[1].strip() or None
        blocks.append(dict(name=name, gstin=g, pos=(round(gs.top / 20), gs.x0)))
    blocks.sort(key=lambda b: b["pos"])
    issuer_role = "buyer" if doc_type == "purchase_order" else "seller"
    other_role = "seller" if issuer_role == "buyer" else "buyer"
    order = [issuer_role, other_role] if not found else [r for r in (issuer_role, other_role)]
    for b in blocks:
        role = next((r for r in order if r not in found), None)
        if role is None:
            break
        found[role] = dict(name=b["name"], gstin=b["gstin"])
    return found


# ------------------------------------------------------------------ totals
def _totals(lines: list[Line], vocab: Vocab, doc: Document) -> None:
    kinds = ["ignore", "round_off", "cgst", "sgst", "igst", "subtotal", "total"]
    money_lines, tax_at = [], []
    for li, ln in enumerate(lines):
        seg0 = ln.segs[0]
        best = None
        for kind in kinds:
            m = match_label(seg0.text, vocab.aliases(kind))
            if m and (best is None or len(m[0]) > len(best[1])):
                best = (kind, m[0], m[1])
        value_text = ln.segs[-1].text if len(ln.segs) > 1 else (best[2] if best else "")
        amount = parse_money(value_text) if (len(ln.segs) > 1 or best) else None
        if amount is not None:
            money_lines.append((li, best[0] if best else None, amount))
        if not best or best[0] == "ignore" or amount is None:
            continue
        kind = best[0]
        if kind in ("cgst", "sgst", "igst"):
            tax_at.append(len(money_lines) - 1)
            if getattr(doc, kind) is None:
                setattr(doc, kind, amount)
                setattr(doc, f"{kind}_rate", parse_percent(seg0.text))
        elif kind == "total":
            doc.total = amount  # the last "total" line wins
        elif getattr(doc, kind) is None:
            setattr(doc, kind, amount)
    # Structural fallback around recognised tax lines: subtotal sits above, total closes the block.
    if tax_at:
        first, last = tax_at[0], tax_at[-1]
        if doc.subtotal is None and first > 0 and money_lines[first - 1][1] is None \
                and money_lines[first - 1][0] == money_lines[first][0] - 1:
            doc.subtotal = money_lines[first - 1][2]; doc.inferred.append("subtotal")
        if doc.total is None:
            tail = [m for m in money_lines[last + 1:] if m[1] is None]
            run = []
            prev = money_lines[last][0]
            for m in money_lines[last + 1:]:
                if m[0] != prev + 1:
                    break
                prev = m[0]
                if m[1] is None:
                    run.append(m)
            if run and tail:
                doc.total = run[-1][2]; doc.inferred.append("total")


# ------------------------------------------------------------------ entry point
def zones(page: Page, vocab: Vocab) -> tuple[Table | None, list[Line], list[Line]]:
    """The line-item table plus the lines above it (header area) and below it (totals area)."""
    table = find_table(page, vocab)
    if table:
        return table, page.lines[: table.header_line], page.lines[table.end_line:]
    return None, page.lines, page.lines


def extract(page: Page, vocab: Vocab, doc_type: str | None = None) -> Document:
    doc = Document(source=page.path, extracted_by="rules+ocr" if page.source == "ocr" else "rules")
    doc.doc_type = doc_type or classify(page, vocab)[0]
    table, top, bottom = zones(page, vocab)
    if table:
        doc.line_items = _line_items(table)

    types = [doc.doc_type] if doc.doc_type in DOC_TYPES else DOC_TYPES
    own = sorted({a for t in types for a in vocab.aliases("doc_number", t)}, key=lambda a: -len(a))
    doc.doc_number = _labelled(top, own, _doc_number)
    doc.doc_date = _labelled(top, vocab.aliases("doc_date"), parse_date)
    if doc.doc_date is None:
        dates = {d for ln in top for s in ln.segs if (d := parse_date(s.text))}
        if len(dates) == 1:
            doc.doc_date = dates.pop(); doc.inferred.append("doc_date")
    ref_aliases = list(vocab.aliases("reference"))
    if doc.doc_type in DOC_TYPES:
        ref_aliases += [a for t in DOC_TYPES if t != doc.doc_type for a in vocab.aliases("doc_number", t) if a not in own]
    doc.reference = _labelled(top, sorted(set(ref_aliases), key=lambda a: -len(a)), _doc_number)

    parties = _parties(page, top, vocab, doc.doc_type)
    for role in ("seller", "buyer"):
        if role in parties:
            setattr(doc, f"{role}_name", parties[role]["name"])
            setattr(doc, f"{role}_gstin", parties[role]["gstin"])
    _totals(bottom, vocab, doc)
    return doc
