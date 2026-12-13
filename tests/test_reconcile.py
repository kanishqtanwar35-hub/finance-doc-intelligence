import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from fdi.ledger import Record, number_core, read_books, read_gstr2b
from fdi.reconcile import one_slip, reconcile
from fdi.workflow import run

ROOT = Path(__file__).resolve().parents[1]
A, B = "27AAPFU0939F1ZV", "29AABCT1332L1ZT"


def rec(source, number="INV/26-27/0102", gstin=A, taxable=1000.0, day=date(2026, 11, 3), **kw):
    tax = round(taxable * 0.09, 2)
    base = dict(gstin=gstin, name="Asha Traders", number=number, date=day, taxable=taxable, cgst=tax, sgst=tax, total=round(taxable + 2 * tax, 2))
    return Record(source, **{**base, **kw})


def only(groups):
    assert len(groups) == 1, [(g.status, list(g.records)) for g in groups]
    return groups[0]


@pytest.fixture(scope="module")
def year(tmp_path_factory):
    out = tmp_path_factory.mktemp("recon")
    subprocess.run([sys.executable, "recon.py", "--out", str(out), "--docs", "60", "--seed", "42"], cwd=ROOT / "synth", check=True, capture_output=True)
    return out


# ------------------------------------------------------------------ matching
@pytest.mark.parametrize("typed", ["INV26270102", "inv-26-27-0102", "INV / 26-27 / 0102", "0102", "102", "INV/26-27/102"])
def test_the_same_number_typed_differently_is_matched(typed):
    assert only(reconcile(None, [rec("books", typed)], [rec("2b")])).status == "Matched"


def test_number_core_ignores_the_financial_year():
    assert number_core("INV/26-27/0102") == ("INV", "102") and number_core("2026-27/INV/045") == ("INV", "45")
    assert one_slip("INV102", "INV120") and one_slip("INV102", "INV12") and not one_slip("INV102", "INV345")


def test_the_third_document_decides_who_has_to_act():
    wrong_books = only(reconcile([rec("bill")], [rec("books", taxable=100.0)], [rec("2b")]))
    wrong_return = only(reconcile([rec("bill")], [rec("books")], [rec("2b", taxable=900.0)]))
    unknown = only(reconcile(None, [rec("books", taxable=100.0)], [rec("2b")]))
    assert [(g.status, g.fix) for g in (wrong_books, wrong_return, unknown)] == [
        ("Amount differs", "Books"), ("Amount differs", "Supplier"), ("Amount differs", "Check")]


def test_a_probable_match_is_never_reported_as_matched():
    g = only(reconcile(None, [rec("books", "INV/26-27/0120")], [rec("2b")]))
    assert (g.status, g.fix) == ("Details differ", "Check")


def test_equal_monthly_bills_are_not_paired_with_each_other():
    april, may = date(2026, 4, 5), date(2026, 5, 5)
    groups = reconcile(None, [rec("books", "R-11", day=april)], [rec("2b", "R-12", day=may)])
    assert sorted(g.status for g in groups) == ["Not booked", "Not in GSTR-2B"]


def test_the_same_number_in_another_year_or_from_another_supplier_is_a_different_document():
    assert len(reconcile(None, [rec("books", "7", taxable=500.0, day=date(2026, 3, 30))], [rec("2b", "7", day=date(2026, 4, 2))])) == 2
    assert len(reconcile(None, [rec("books")], [rec("2b", gstin=B, name="Bharat Steel")])) == 2


def test_rows_of_one_voucher_are_added_and_a_second_voucher_is_a_duplicate():
    parts = [rec("books", taxable=600.0, voucher="9"), rec("books", taxable=400.0, voucher="9")]
    assert only(reconcile(None, parts, [rec("2b")])).status == "Matched"
    twice = only(reconcile(None, [rec("books", voucher="9"), rec("books", voucher="31")], [rec("2b")]))
    assert twice.status == "Booked twice" and twice.at_stake == 180.0


def test_credit_notes_count_as_negative_tax_and_blocked_credit_is_not_matched():
    note = only(reconcile(None, [rec("books", kind="credit_note")], []))
    assert note.status == "Not in GSTR-2B" and note.at_stake == -180.0 and "keep it in the books" in note.action
    assert only(reconcile(None, [rec("books")], [rec("2b", itc_available=False)])).status == "Credit not available"


# ------------------------------------------------------------------ files
def register(path, header, rows):
    wb = Workbook()
    for r in [["Asha & Co"], ["Purchase Register"], [], header, *rows]:
        wb.active.append(r)
    wb.save(path)
    return path


def test_register_columns_are_found_by_name_and_several_tax_ledgers_are_added(tmp_path):
    f = register(tmp_path / "r.xlsx", ["Date", "Particulars", "Voucher Type", "Voucher No.", "Supplier Invoice No.", "GSTIN/UIN", "Gross Total",
                                       "Input CGST 9%", "Input CGST 2.5%", "Input SGST 9%", "Input SGST 2.5%"],
                 [[date(2026, 11, 3), "Asha Traders", "Purchase", 1, 102.0, A, 1180, 80, 10, 80, 10],
                  ["4-Nov-26", "Asha Traders", "Debit Note", 2, "CN-7", A, "(118.00)", "(9.00)", None, "(9.00)", None],
                  [None, "Grand Total", None, None, None, None, 1062, 71, 10, 71, 10]])
    a, b = read_books(f)
    assert (a.number, a.cgst, a.sgst, a.taxable, a.kind) == ("102", 90, 90, 1000, "invoice")
    assert (b.kind, b.taxable, b.date, b.sign) == ("credit_note", 100, date(2026, 11, 4), -1)


def test_a_register_without_the_needed_columns_says_what_is_missing(tmp_path):
    with pytest.raises(ValueError, match="supplier invoice number"):
        read_books(register(tmp_path / "r.xlsx", ["Date", "Particulars", "Gross Total"], [["1-Nov-26", "X", 5]]))


def two_b(tmp_path, name="2b.json", **sections):
    f = tmp_path / name
    f.write_text(json.dumps({"data": {"gstin": B, "rtnprd": "112026", "docdata": sections}}), encoding="utf-8")
    return f


def test_gstr2b_json_with_rate_items_notes_and_blocked_credit(tmp_path):
    item = lambda t: dict(txval=t, cgst=t * 0.09, sgst=t * 0.09, igst=0, cess=0)
    records, info = read_gstr2b(two_b(
        tmp_path,
        b2b=[dict(ctin=A, trdnm="ASHA", inv=[dict(inum="1", dt="03-11-2026", val=1180, rev="Y", itcavl="N", rsn="P", items=[item(600), item(400)])])],
        cdnr=[dict(ctin=A, trdnm="ASHA", nt=[dict(ntnum="C1", typ="C", dt="04-11-2026", val=118, itcavl="Y", **item(100)),
                                             dict(ntnum="D1", typ="D", dt="04-11-2026", val=118, itcavl="Y", **item(100))])],
        impg=[dict(boenum=1)]))
    assert info == dict(gstin=B, period="112026", not_reconciled=["IMPG"])
    assert [(r.kind, r.taxable, r.itc_available) for r in records] == [("invoice", 1000, False), ("credit_note", 100, True), ("debit_note", 100, True)]
    assert "another state" in records[0].notes[0] and "Reverse charge" in records[0].notes[1]


def test_an_amendment_in_a_later_month_replaces_the_original(tmp_path):
    inv = lambda n, v, **k: dict(inum=n, dt="03-11-2026", val=v * 1.18, txval=v, cgst=v * 0.09, sgst=v * 0.09, itcavl="Y", **k)
    first = two_b(tmp_path, "nov.json", b2b=[dict(ctin=A, trdnm="Asha Traders", inv=[inv("INV/26-27/0120", 900)])])
    later = two_b(tmp_path, "dec.json", b2ba=[dict(ctin=A, trdnm="Asha Traders", inv=[inv("INV/26-27/0102", 1000, oinum="INV/26-27/0120", oidt="03-11-2026")])])
    g = only(reconcile(None, [rec("books")], read_gstr2b(first)[0] + read_gstr2b(later)[0]))
    assert g.status == "Matched" and "amended" in g.notes[0]


def test_portal_excel_and_json_read_the_same(year):
    show = lambda f: sorted((r.gstin, r.number, r.kind, r.date, r.taxable, r.igst, r.cgst, r.sgst, r.total, r.itc_available) for r in read_gstr2b(year / f)[0])
    assert show("gstr2b.xlsx") == show("gstr2b.json") and show("gstr2b.json")


def test_wrong_files_are_refused_with_a_reason(tmp_path, year):
    with pytest.raises(ValueError, match="no B2B sheet"):
        read_gstr2b(year / "purchase_register.xlsx")
    (tmp_path / "x.json").write_text("{}")
    with pytest.raises(ValueError, match="not a GSTR-2B file"):
        read_gstr2b(tmp_path / "x.json")
    with pytest.raises(ValueError, match="belongs to"):
        run([year / "purchase_register.xlsx"], [year / "gstr2b.json"], client_gstin=A)


# ------------------------------------------------------------------ end to end
def test_a_planted_year_is_resolved_and_exported(year, tmp_path):
    out, xml = tmp_path / "r.xlsx", tmp_path / "t.xml"
    done = subprocess.run([sys.executable, "-m", "fdi", "reconcile", "--bills", str(year / "bills"), "--books", str(year / "purchase_register.xlsx"),
                           "--gstr2b", str(year / "gstr2b.json"), "--excel", str(out), "--tally", str(xml), "--learned", str(tmp_path / "none.json")],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    truth = json.loads((year / "truth.json").read_text())["cases"]
    rows = list(load_workbook(out)["All_Documents"].iter_rows(min_row=2, values_only=True))
    for status in {c["status"] for c in truth}:
        assert sum(r[0] == status for r in rows) == sum(c["status"] == status for c in truth), status

    vouchers = ET.parse(xml).getroot().findall(".//VOUCHER")
    booked = {c["bill"] for c in truth if c["books_rows"]}
    assert vouchers
    for v in vouchers:
        legs = [(e.findtext("ISDEEMEDPOSITIVE"), float(e.findtext("AMOUNT"))) for e in v.findall("ALLLEDGERENTRIES.LIST")]
        assert abs(sum(a for _, a in legs)) < 0.005                               # debits equal credits
        assert all((side == "Yes") == (a < 0) for side, a in legs)
        assert v.findtext("NARRATION").rsplit(" ", 1)[-1] not in booked           # never books a bill twice


def test_a_bill_that_may_already_be_booked_is_held_back_from_tally():
    from fdi import tally

    month = date(2026, 5, 20)
    groups = reconcile([rec("bill")], [rec("books", "999", day=month, name="ASHA TRADERS")], [])
    ready, held = tally.split(groups)
    assert not ready and "May already be booked" in held[0][1]


def test_text_from_a_supplier_cannot_become_a_formula_or_break_the_xml(tmp_path):
    from fdi import tally
    from fdi.recon_export import to_workbook

    name = '=HYPERLINK("http://x","Pay & <go>")'
    groups = reconcile([rec("bill", name=name)], [], [rec("2b", name=name)])
    names = tally.load_ledgers(None)
    to_workbook(groups, tmp_path / "o.xlsx", names)
    assert load_workbook(tmp_path / "o.xlsx")["All_Documents"]["C2"].data_type == "s"
    assert name in [e.text for e in ET.fromstring(tally.to_xml(groups, names)).iter("LEDGERNAME")]


def test_own_ledger_names_are_used_and_mistakes_in_the_file_are_named(tmp_path):
    from fdi import tally

    f = tmp_path / "l.json"
    f.write_text(json.dumps(dict(purchase="Purchase @18%", parties={A: "Asha Traders (Pune)"})))
    names = tally.load_ledgers(f, [rec("books", name="Asha")])
    assert tally.entries(rec("bill"), names) == [("Purchase @18%", 1000.0), ("Input CGST", 90.0), ("Input SGST", 90.0), ("Asha Traders (Pune)", -1180.0)]
    f.write_text(json.dumps(dict(purchases="x")))
    with pytest.raises(ValueError, match="purchases"):
        tally.load_ledgers(f)
