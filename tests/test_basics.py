from datetime import date

from fdi.gstin import check_char, is_valid, state_code
from fdi.parse import looks_numeric, parse_date, parse_money, parse_number, parse_percent
from fdi.vocab import Vocab, match_label, normalise


def test_gstin_check_character_matches_a_published_example():
    assert check_char("27AAPFU0939F1Z") == "V"
    assert is_valid("27AAPFU0939F1ZV")
    assert not is_valid("27AAPFU0939F1ZX")
    assert not is_valid("not a gstin") and not is_valid(None)
    assert state_code("27AAPFU0939F1ZV") == "27"


def test_money_handles_indian_grouping_prefixes_and_rate_labels():
    assert parse_money("Rs. 1,23,456.50") == 123456.5
    assert parse_money("INR 2,300.00") == 2300.0
    assert parse_money("IGST @ 5% 6,433.97") == 6433.97  # the 5 before % is not an amount
    assert parse_money("-0.41") == -0.41
    assert parse_money("no numbers") is None


def test_dates_in_every_generated_format():
    for text in ("03/11/2026", "03-11-2026", "03.11.2026", "03-Nov-2026", "03 Nov 2026", "3 November 2026",
                 "November 03, 2026", "2026-11-03"):
        assert parse_date(text) == date(2026, 11, 3), text
    assert parse_date("QT/26-27/0158") is None


def test_quantities_and_percentages():
    assert parse_number("10 Nos") == 10 and parse_number("2.5") == 2.5
    assert parse_percent("CGST (9%)") == 9 and parse_percent("CGST") is None
    assert looks_numeric("1,225.25") and looks_numeric("18%") and not looks_numeric("Ball Pen (Pack of 50)")


def test_label_matching_respects_word_boundaries_and_dots():
    v = Vocab()
    assert match_label("Invoice No: INV-1", v.aliases("doc_number", "invoice")) == ("invoice no", "INV-1")
    assert match_label("Totally different", v.aliases("total")) is None
    assert match_label("Sub Total", v.aliases("total")) is None
    assert match_label("Doc. No: X1", ["doc no"]) == ("doc no", "X1")
    assert normalise("W.O. No:") == "wo no"


def test_learned_aliases_round_trip(tmp_path):
    path = tmp_path / "learned.json"
    v = Vocab(path)
    assert v.add("total", None, "Bill Amount") and not v.add("total", None, "bill amount")
    assert v.add("doc_number", "invoice", "Voucher No")
    v.save()
    again = Vocab(path)
    assert "bill amount" in again.aliases("total") and "voucher no" in again.aliases("doc_number", "invoice")
    again.remove("total", None, "bill amount")
    assert "bill amount" not in again.aliases("total")
