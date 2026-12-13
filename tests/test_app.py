import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from pathlib import Path  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "app" / "review_app.py")


def test_review_screen_renders_results_for_loaded_pages(load, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, pages = load("test_core")
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["pages"] = pages[:5]
    at.run()
    assert not at.exception
    assert at.metric[0].value == "5"
    assert len(at.dataframe[0].value) == 5


def test_review_screen_waits_when_nothing_is_loaded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception and at.info


def test_reconciliation_screen_waits_for_files_and_shows_a_result(tmp_path, monkeypatch):
    from datetime import date

    from fdi.ledger import Record
    from fdi.reconcile import reconcile
    from fdi.tally import load_ledgers
    from fdi.workflow import Reconciliation

    monkeypatch.chdir(tmp_path)
    app = str(Path(APP).with_name("reconcile_app.py"))
    at = AppTest.from_file(app, default_timeout=30).run()
    assert not at.exception and at.button[0].disabled
    book = Record("books", gstin="27AAPFU0939F1ZV", name="Asha", number="1", date=date(2026, 11, 3), taxable=100.0, cgst=9.0, sgst=9.0)
    at.session_state["done"] = (Reconciliation(reconcile(None, [book], []), load_ledgers(None), [], ["1 entry read"]), b"x")
    at.run()
    assert not at.exception and at.dataframe[0].value["Status"].tolist() == ["Not in GSTR-2B"]
