"""Generate a synthetic corpus of Indian GST paperwork with ground truth.

Every document is rendered to PDF from a vendor profile (layout, label
vocabulary, number and date formats). A share of documents is turned into
noisy scans, and a share carries one planted error so the validator can be
scored. Nothing here is real: names, GSTINs and amounts are invented.

    python synth/generate.py --out data --seed-base 100
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from fdi.gstin import check_char

from profiles import BUYERS, CORE, ITEMS, NEW

W, H = A4
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
REF_LABELS_CORE = ["Reference", "Ref No", "Ref", "Reference No"]
REF_LABELS_NEW = ["Linked Doc", "Orig. Doc", "Against Doc", "Base Doc"]
CUES = {
    "invoice": "Terms: Payment due within 30 days of invoice date.",
    "quotation": "This quotation is valid for 15 days from the date of issue.",
    "purchase_order": "Please supply the above items as per the agreed delivery schedule.",
    "credit_note": "Credit issued against goods returned or rate difference.",
}
SINGLE_ERRORS = ["line_math", "subtotal_sum", "tax_math", "total_sum", "gstin_invalid", "tax_type"]


# ---------------------------------------------------------------- helpers
def make_gstin(rng: random.Random, state: str) -> str:
    pan = "".join(rng.choice(LETTERS) for _ in range(5)) + f"{rng.randint(0, 9999):04d}" + rng.choice(LETTERS)
    first14 = f"{state}{pan}{rng.randint(1, 3)}Z"
    return first14 + check_char(first14)


def break_gstin(rng: random.Random, gstin: str) -> str:
    wrong = rng.choice([c for c in "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ" if c != gstin[-1]])
    return gstin[:-1] + wrong


def fmt_money(x: float, style: str) -> str:
    if style == "plain":
        return f"{x:.2f}"
    if style == "western":
        return f"{x:,.2f}"
    neg = x < 0
    whole, frac = f"{abs(x):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + f"{whole}.{frac}"


def fmt_qty(q: float, unit: str) -> str:
    s = f"{q:g}"
    return f"{s} {unit}" if unit else s


def doc_number(rng: random.Random, doc_type: str, seq: int) -> str:
    code = {"invoice": "INV", "quotation": "QT", "purchase_order": "PO", "credit_note": "CN"}[doc_type]
    style = rng.randint(0, 3)
    if style == 0:
        return f"{code}-2026-{seq:04d}"
    if style == 1:
        return f"{code}/26-27/{seq:04d}"
    if style == 2:
        return f"{code}{rng.randint(10, 99)}{seq:05d}"
    return f"2026-27/{code}/{seq:03d}"


# ---------------------------------------------------------------- content
def build_document(rng: random.Random, profile: dict, doc_type: str, seq: int, buyers: list[dict]) -> dict:
    counterparty = rng.choice(buyers)
    issuer = dict(name=profile["name"], gstin=profile["gstin"], city=profile["city"], state=profile["state"])
    if doc_type == "purchase_order":
        seller, buyer = counterparty, issuer
    else:
        seller, buyer = issuer, counterparty

    show_hsn, show_gst = profile["show_hsn"], profile["show_gst_col"]
    n = rng.choice([1, 2, 2, 3, 3, 4, 5, 6, 8])
    chosen = rng.sample(ITEMS, n)
    if not show_gst:  # one rate for the whole document
        rate_pct = rng.choice([5, 12, 18, 18, 18, 28])
        chosen = [(d, h, rate_pct, lo, hi) for d, h, _, lo, hi in chosen]
    lines = []
    for desc, hsn, gst, lo, hi in chosen:
        qty = float(rng.choice([1, 1, 2, 3, 4, 5, 6, 10, 12, 20, 25, 50]))
        if rng.random() < 0.08:
            qty = rng.choice([0.5, 1.5, 2.5, 7.5])
        rate = round(rng.uniform(lo, hi) / 5) * 5.0
        if rng.random() < 0.25:
            rate = round(rate + rng.choice([0.5, 0.25, 0.75]), 2)
        lines.append(dict(description=desc, hsn=hsn if show_hsn else None, qty=qty, rate=rate,
                          amount=round(qty * rate, 2), gst_rate=float(gst) if show_gst else None, _gst=float(gst)))
    d = date(2026, 4, 1) + timedelta(days=rng.randint(0, 222))
    doc = dict(
        doc_type=doc_type, doc_number=doc_number(rng, doc_type, seq), doc_date=d.isoformat(), reference=None,
        seller_name=seller["name"], seller_gstin=seller["gstin"], buyer_name=buyer["name"], buyer_gstin=buyer["gstin"],
        line_items=lines, planted=[],
        _issuer=issuer, _counterparty=counterparty, _vendor=profile["id"],
    )
    if doc_type == "credit_note" or (doc_type == "invoice" and rng.random() < 0.35):
        other = "invoice" if doc_type == "credit_note" else rng.choice(["quotation", "purchase_order"])
        doc["reference"] = doc_number(rng, other, rng.randint(1, 900))
    finish_totals(doc, profile)
    return doc


def finish_totals(doc: dict, profile: dict, force_tax_type: str | None = None) -> None:
    """Compute subtotal, tax and total from the printed line amounts."""
    lines = doc["line_items"]
    subtotal = round(sum(l["amount"] for l in lines), 2)
    tax = round(sum(l["amount"] * l["_gst"] / 100 for l in lines), 2)
    intra = doc["seller_gstin"][:2] == doc["buyer_gstin"][:2]
    kind = force_tax_type or ("intra" if intra else "inter")
    doc["_rate"] = lines[0]["_gst"] if not profile["show_gst_col"] else None
    if kind == "intra":
        half = round(tax / 2, 2)
        doc.update(cgst=half, sgst=half, igst=None)
        tax = half * 2
    else:
        doc.update(cgst=None, sgst=None, igst=tax)
    doc["subtotal"] = subtotal
    total = round(subtotal + tax, 2)
    doc["_round_off"] = None
    if profile["round_off"]:
        rounded = float(round(total))
        doc["_round_off"] = round(rounded - total, 2)
        total = rounded
    doc["total"] = total


def plant_error(rng: random.Random, doc: dict, profile: dict, kind: str) -> None:
    lines = doc["line_items"]
    bump = lambda v: round(v + rng.choice([-1, 1]) * max(10.0, round(abs(v) * rng.uniform(0.03, 0.12), 0)), 2)

    def retotal():
        tax = (doc["cgst"] or 0) + (doc["sgst"] or 0) + (doc["igst"] or 0)
        total = round(doc["subtotal"] + tax, 2)
        if profile["round_off"]:
            rounded = float(round(total))
            doc["_round_off"] = round(rounded - total, 2)
            total = rounded
        doc["total"] = total

    if kind == "line_math":
        l = rng.choice(lines)
        l["amount"] = bump(l["amount"])
        finish_totals(doc, profile)  # everything downstream agrees with the wrong line
    elif kind == "subtotal_sum":
        doc["subtotal"] = bump(doc["subtotal"])
        retotal()
    elif kind == "tax_math":
        key = "igst" if doc["igst"] is not None else rng.choice(["cgst", "sgst"])
        doc[key] = bump(doc[key])
        retotal()
    elif kind == "total_sum":
        doc["total"] = bump(doc["total"])
        if profile["round_off"]:
            doc["total"] = float(round(doc["total"]))
    elif kind == "gstin_invalid":
        key = rng.choice(["seller_gstin", "buyer_gstin"])
        doc[key] = break_gstin(rng, doc[key])
    elif kind == "tax_type":
        intra = doc["seller_gstin"][:2] == doc["buyer_gstin"][:2]
        finish_totals(doc, profile, force_tax_type="inter" if intra else "intra")
    doc["planted"].append(kind)


# ---------------------------------------------------------------- rendering
class Pen:
    def __init__(self, path: str):
        self.c = canvas.Canvas(path, pagesize=A4)

    def text(self, x, y, s, size=9, bold=False, align="l"):
        font = "Helvetica-Bold" if bold else "Helvetica"
        self.c.setFont(font, size)
        if align == "r":
            self.c.drawRightString(x, y, s)
        elif align == "c":
            self.c.drawCentredString(x, y, s)
        else:
            self.c.drawString(x, y, s)

    def rule(self, y, x0=40, x1=555, width=0.6):
        self.c.setLineWidth(width)
        self.c.line(x0, y, x1, y)


def party_lines(profile, party, label=None, same_line=False):
    out = []
    if label and same_line:
        out.append((f"{label}: {party['name']}", True))
    else:
        if label:
            out.append((f"{label}:" if profile["layout"] in "AB" else label, True))
        out.append((party["name"], False))
    out.append((party["city"], False))
    out.append((f"{profile['gstin_label']}: {party['gstin']}", False))
    return out


def render(doc: dict, profile: dict, path: str) -> None:
    p = Pen(path)
    lay, t = profile["layout"], doc["doc_type"]
    issuer = dict(doc["_issuer"])
    other = dict(doc["_counterparty"])
    # printed GSTINs come from the document so that planted GSTIN errors show up
    seller = dict(name=doc["seller_name"], gstin=doc["seller_gstin"])
    buyer = dict(name=doc["buyer_name"], gstin=doc["buyer_gstin"])
    if t == "purchase_order":
        issuer.update(buyer); other.update(seller)
        other_label = profile["seller"]
    else:
        issuer.update(seller); other.update(buyer)
        other_label = profile["buyer"]
    title = profile["title"][t]
    d = date.fromisoformat(doc["doc_date"]).strftime(profile["date_fmt"])
    meta = [(profile["num"][t], doc["doc_number"]), (profile["date"], d)]
    if doc["reference"]:
        meta.append((profile["ref"], doc["reference"]))

    if lay == "A":
        p.text(40, 800, issuer["name"], 15, True)
        p.text(40, 786, issuer["city"]); p.text(40, 774, f"{profile['gstin_label']}: {issuer['gstin']}")
        p.text(555, 800, title, 16, True, "r")
        y = 778
        for lab, val in meta:
            p.text(380, y, f"{lab}:"); p.text(465, y, val, bold=True); y -= 14
        y = 728
        for s, b in party_lines(profile, other, other_label):
            p.text(40, y, s, bold=b); y -= 12
        ty = 660
    elif lay == "B":
        p.text(W / 2, 806, title, 18, True, "c")
        p.text(W / 2, 786, issuer["name"], 13, True, "c")
        p.text(W / 2, 773, issuer["city"], align="c")
        p.text(W / 2, 761, f"{profile['gstin_label']}: {issuer['gstin']}", align="c")
        p.rule(752)
        p.text(40, 736, f"{meta[0][0]}: {meta[0][1]}", 10)
        p.text(555, 736, f"{meta[1][0]}: {meta[1][1]}", 10, align="r")
        if len(meta) > 2:
            p.text(40, 722, f"{meta[2][0]}: {meta[2][1]}", 10)
        y = 700
        for s, b in party_lines(profile, other, other_label):
            p.text(40, y, s, bold=b); y -= 12
        ty = 632
    elif lay == "C":
        p.text(40, 800, title, 18, True)
        xs = [360, 470]
        for (lab, val), x in zip(meta[:2], xs):
            p.text(x, 806, lab, 8); p.text(x, 793, val, 10, True)
        if len(meta) > 2:
            p.text(360, 774, meta[2][0], 8); p.text(360, 761, meta[2][1], 10, True)
        p.rule(748)
        left, right = (seller, profile["seller"]), (buyer, profile["buyer"])
        for (party, lab), x in ((left, 40), (right, 310)):
            full = dict(issuer if party["name"] == issuer["name"] else other); full.update(party)
            y = 732
            for s, b in party_lines(profile, full, lab):
                p.text(x, y, s, bold=b); y -= 12
        ty = 660
    else:  # D
        p.text(555, 805, issuer["name"], 14, True, "r")
        p.text(555, 792, issuer["city"], align="r")
        p.text(555, 780, f"{profile['gstin_label']}: {issuer['gstin']}", align="r")
        p.text(40, 805, title, 17, True)
        y = 770
        for lab, val in meta:
            p.text(40, y, lab); p.text(170, y, val, bold=True); y -= 14
        y = 748
        for s, b in party_lines(profile, other, other_label, same_line=True):
            p.text(330, y, s, bold=b); y -= 12
        ty = 690

    # ---- line item table
    widths = dict(sno=28, hsn=58, qty=58, rate=72, amount=84, gst_rate=48)
    order = [k for k in profile["col_order"] if not (k == "hsn" and not profile["show_hsn"])]
    if profile["show_gst_col"] and "gst_rate" not in order:
        order.append("gst_rate")
    desc_w = 515 - sum(widths[k] for k in order if k != "description")
    x = 40
    cols = []
    for k in order:
        w = desc_w if k == "description" else widths[k]
        cols.append((k, x, w)); x += w
    left_aligned = {"sno", "description", "hsn"}
    p.c.setFillGray(0.9); p.c.rect(40, ty - 5, 515, 17, stroke=0, fill=1); p.c.setFillGray(0)
    for k, cx, w in cols:
        if k in left_aligned:
            p.text(cx + 3, ty, profile["cols"][k], 9, True)
        else:
            p.text(cx + w - 3, ty, profile["cols"][k], 9, True, "r")
    y = ty - 18
    for i, l in enumerate(doc["line_items"], 1):
        desc = l["description"]
        wrap = []
        if stringWidth(desc, "Helvetica", 9) > desc_w - 8:
            words, cur = desc.split(), ""
            for wd in words:
                if stringWidth((cur + " " + wd).strip(), "Helvetica", 9) > desc_w - 8:
                    wrap.append(cur); cur = wd
                else:
                    cur = (cur + " " + wd).strip()
            wrap.append(cur)
        else:
            wrap = [desc]
        cells = dict(sno=str(i), description=wrap[0], hsn=l["hsn"] or "", qty=fmt_qty(l["qty"], profile["qty_unit"]),
                     rate=fmt_money(l["rate"], profile["money"]), amount=fmt_money(l["amount"], profile["money"]),
                     gst_rate=f"{l['_gst']:g}%")
        for k, cx, w in cols:
            if k in left_aligned:
                p.text(cx + 3, y, cells[k])
            else:
                p.text(cx + w - 3, y, cells[k], align="r")
        for extra in wrap[1:]:
            y -= 11
            p.text([cx for k, cx, w in cols if k == "description"][0] + 3, y, extra)
        y -= 16
    p.rule(y + 8)

    # ---- totals
    def rate_label(name, pct):
        if profile["show_gst_col"] or pct is None:
            return name
        return f"{name} @ {pct:g}%" if profile["rate_style"] == "@" else f"{name} ({pct:g}%)"

    m = lambda v: profile["prefix"] + fmt_money(v, profile["money"])
    rows = [(profile["subtotal"], m(doc["subtotal"]), False)]
    half = doc["_rate"] / 2 if doc["_rate"] is not None else None
    if doc["igst"] is not None:
        rows.append((rate_label("IGST", doc["_rate"]), m(doc["igst"]), False))
    else:
        rows.append((rate_label("CGST", half), m(doc["cgst"]), False))
        rows.append((rate_label("SGST", half), m(doc["sgst"]), False))
    if doc["_round_off"] is not None:
        rows.append(("Round Off", fmt_money(doc["_round_off"], "plain"), False))
    rows.append((profile["total"], m(doc["total"]), True))
    y -= 8
    for lab, val, bold in rows:
        if lay in "AC":
            p.text(350, y, lab, 10 if bold else 9, bold)
        elif lay == "B":
            p.text(455, y, f"{lab}:", 10 if bold else 9, bold, "r")
        else:
            p.text(330, y, lab, 10 if bold else 9, bold)
        p.text(555, y, val, 10 if bold else 9, bold, "r")
        y -= 15
    y -= 20
    if profile["cues"]:
        p.text(40, y, CUES[t], 8)
    else:
        p.text(40, y, f"Subject to {profile['city'].split(',')[0]} jurisdiction. E. & O.E.", 8)
    p.text(555, y - 40, "Authorised Signatory", 9, align="r")
    p.c.showPage(); p.c.save()


def to_scan(pdf: Path, rng: random.Random) -> None:
    """Replace a digital PDF with a noisy, slightly rotated image-only PDF."""
    import numpy as np
    from PIL import Image, ImageFilter

    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", "150", "-gray", "-png", str(pdf), f"{td}/p"], check=True)
        img = Image.open(next(Path(td).glob("p*.png"))).convert("L")
    img = img.rotate(rng.uniform(-0.7, 0.7), resample=Image.BICUBIC, fillcolor=255)
    arr = np.asarray(img, dtype=np.float32)
    noise = np.random.default_rng(rng.randint(0, 10**9)).normal(0, 9, arr.shape)
    img = Image.fromarray(np.clip(arr * rng.uniform(0.93, 1.0) + noise, 0, 255).astype("uint8"))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.7)))
    img.convert("RGB").save(pdf, "PDF", resolution=150, quality=70)


# ---------------------------------------------------------------- corpus
def clean_truth(doc: dict) -> dict:
    out = {k: v for k, v in doc.items() if not k.startswith("_")}
    out["line_items"] = [{k: v for k, v in l.items() if not k.startswith("_")} for l in doc["line_items"]]
    # Printed but not scored: document-level tax rates and round-off, kept so the
    # validator can be run on ground truth alone.
    r = doc["_rate"]
    out["igst_rate"] = r if doc["igst"] is not None else None
    out["cgst_rate"] = out["sgst_rate"] = (r / 2 if r is not None and doc["cgst"] is not None else None)
    out["round_off"] = doc["_round_off"]
    return out


def make_split(name: str, out: Path, seed: int, n: int, profiles: list[dict], group_of: dict,
               scan_share: float, error_share: float, buyers: list[dict]) -> list[dict]:
    rng = random.Random(seed)
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    docs, seq = [], 100
    types = ["invoice"] * 5 + ["quotation"] * 2 + ["purchase_order"] * 2 + ["credit_note"]
    while len(docs) < n:
        profile = rng.choice(profiles)
        t = rng.choice(types)
        seq += rng.randint(1, 9)
        doc = build_document(rng, profile, t, seq, buyers)
        batch = [doc]
        roll = rng.random()
        if t == "quotation" and roll < 0.30 and len(docs) + 2 <= n:
            inv = copy.deepcopy(doc)
            seq += 1
            inv.update(doc_type="invoice", doc_number=doc_number(rng, "invoice", seq), reference=doc["doc_number"], planted=[],
                       doc_date=(date.fromisoformat(doc["doc_date"]) + timedelta(days=rng.randint(2, 20))).isoformat())
            if rng.random() < 0.5:
                l = rng.choice(inv["line_items"])
                l["rate"] = round(l["rate"] * rng.uniform(1.04, 1.15), 0)
                l["amount"] = round(l["qty"] * l["rate"], 2)
                finish_totals(inv, profile)
                inv["planted"].append("quote_mismatch")
            batch.append(inv)
        elif t == "invoice" and roll < 0.07 and len(docs) + 2 <= n:
            dup = copy.deepcopy(doc)
            dup["planted"] = ["duplicate"]
            batch.append(dup)
        for b in batch:
            if not b["planted"] and rng.random() < error_share:
                plant_error(rng, b, profile, rng.choice(SINGLE_ERRORS))
            b["id"] = f"{name}-{len(docs) + 1:04d}"
            b["file"] = f"{name}/{b['id']}.pdf"
            b["vendor_group"] = group_of[profile["id"]]
            b["scanned"] = rng.random() < scan_share
            render(b, profile, str(out / b["file"]))
            if b["scanned"]:
                to_scan(out / b["file"], rng)
            docs.append(b)
    truth = [clean_truth(d) | {"vendor": d["_vendor"]} for d in docs]
    (folder / "truth.json").write_text(json.dumps(truth, indent=1))
    return truth


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--seed-base", type=int, default=100)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every split size (use 0.1 for a smoke run)")
    ap.add_argument("--scan-share", type=float, default=0.2, help="share of documents turned into noisy scans")
    a = ap.parse_args()
    out = Path(a.out)
    rng = random.Random(a.seed_base)
    core, new = copy.deepcopy(CORE), copy.deepcopy(NEW)
    for i, pr in enumerate(core):
        pr["gstin"] = make_gstin(rng, pr["state"]); pr["ref"] = REF_LABELS_CORE[i % 4]
    for i, pr in enumerate(new):
        pr["gstin"] = make_gstin(rng, pr["state"]); pr["ref"] = REF_LABELS_NEW[i % 4]
    buyers = [dict(name=n, state=s, city=c, gstin=make_gstin(rng, s)) for n, s, c in BUYERS]
    group = {p["id"]: "core" for p in core} | {p["id"]: "new" for p in new}
    k = lambda n: max(4, int(n * a.scale))
    sizes = {}
    sizes["dev"] = len(make_split("dev", out, a.seed_base + 1, k(160), core, group, a.scan_share, 0.3, buyers))
    sizes["feedback"] = len(make_split("feedback", out, a.seed_base + 2, k(72), new, group, a.scan_share, 0.3, buyers))
    sizes["test_core"] = len(make_split("test_core", out, a.seed_base + 3, k(200), core, group, a.scan_share, 0.3, buyers))
    sizes["test_new"] = len(make_split("test_new", out, a.seed_base + 4, k(200), new, group, a.scan_share, 0.3, buyers))
    print(json.dumps(sizes))


if __name__ == "__main__":
    main()
