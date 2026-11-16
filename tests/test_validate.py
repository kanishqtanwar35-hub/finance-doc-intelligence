import pytest

from fdi.schema import Document, LineItem
from fdi.validate import validate, validate_batch

S, B_SAME, B_OTHER = "27AAPFU0939F1ZV", "27AAPFU0939F1ZV", "24AAACR5055K1Z5"


def make(**kw) -> Document:
    """A clean inter-state invoice: 2 x 100 + 1 x 50 = 250, IGST 18% = 45, total 295."""
    base = dict(doc_type="invoice", doc_number="INV-1", doc_date="2026-11-03", seller_name="Seller", buyer_name="Buyer",
                seller_gstin=S, buyer_gstin="29AAGCB7383J1Z4",
                line_items=[LineItem(description="A", qty=2, rate=100, amount=200), LineItem(description="B", qty=1, rate=50, amount=50)],
                subtotal=250, igst=45, igst_rate=18, total=295)
    base.update(kw)
    return Document(**base)


def errors(doc):
    return {f.rule for f in validate(doc) if f.severity == "error"}


def test_clean_document_raises_nothing():
    assert validate(make()) == []


@pytest.mark.parametrize("change, rule", [
    (dict(line_items=[LineItem(description="A", qty=2, rate=100, amount=210), LineItem(description="B", qty=1, rate=50, amount=50)],
          subtotal=260, igst=46.8, total=306.8), "line_math"),
    (dict(subtotal=260, total=305), "subtotal_sum"),
    (dict(igst=50, total=300), "tax_math"),
    (dict(total=300), "total_sum"),
    (dict(seller_gstin="27AAPFU0939F1ZX"), "gstin_invalid"),
    (dict(buyer_gstin=B_SAME), "tax_type"),
])
def test_each_error_fires_exactly_its_own_rule(change, rule):
    assert errors(make(**change)) == {rule}


def test_intra_state_needs_cgst_and_sgst():
    ok = make(buyer_gstin=B_SAME, igst=None, igst_rate=None, cgst=22.5, sgst=22.5, cgst_rate=9, sgst_rate=9)
    assert errors(ok) == set()
    assert errors(make(igst=None, igst_rate=None, cgst=22.5, sgst=22.5, cgst_rate=9, sgst_rate=9)) == {"tax_type"}


def test_per_line_rates_are_used_when_printed():
    lines = [LineItem(description="A", qty=2, rate=100, amount=200, gst_rate=18), LineItem(description="B", qty=1, rate=50, amount=50, gst_rate=5)]
    assert errors(make(line_items=lines, igst=38.5, igst_rate=None, total=288.5)) == set()
    assert errors(make(line_items=lines, igst=45, igst_rate=None, total=295)) == {"tax_math"}


def test_round_off_is_tolerated_but_real_differences_are_not():
    assert errors(make(igst=45.4, igst_rate=None, total=295)) == set()          # rounded to the rupee
    assert errors(make(igst=45.4, igst_rate=None, total=295, round_off=-0.4)) == set()
    assert errors(make(igst=45.4, igst_rate=None, total=297)) == {"total_sum"}


def test_missing_and_inferred_fields_are_warnings_not_errors():
    flags = validate(make(doc_number=None, inferred=["total"]))
    assert {f.rule for f in flags} == {"missing_field", "inferred_field"}
    assert all(f.severity == "warning" for f in flags)


def test_duplicate_is_caught_even_when_one_copy_has_a_mistyped_gstin():
    a, b = make(), make(seller_gstin="27AAPFU0939F1ZX")
    assert {f.rule for f in validate_batch([a, b]).get(1, [])} == {"duplicate"}
    assert validate_batch([a, make(doc_number="INV-2")]) == {}


def test_invoice_is_compared_with_the_quotation_it_refers_to():
    quote = make(doc_type="quotation", doc_number="QT-9")
    same = make(reference="QT-9")
    dearer = make(reference="QT-9", line_items=[LineItem(description="A", qty=2, rate=110, amount=220), LineItem(description="B", qty=1, rate=50, amount=50)])
    assert validate_batch([quote, same]) == {}
    assert {f.rule for f in validate_batch([quote, dearer])[1]} == {"quote_mismatch"}
