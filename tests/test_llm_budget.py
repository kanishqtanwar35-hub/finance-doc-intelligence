import pytest

from fdi import llm
from fdi.schema import Document

TEXT = "SALES BILL  Voucher No: INV-77  Bill Amount 1,180.00"


def fake(answer, calls):
    def transport(url, payload, key):
        calls.append((url, key))
        return {"choices": [{"message": {"content": answer}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
    return transport


def test_off_by_default_makes_no_call(monkeypatch):
    monkeypatch.delenv("FDI_LLM_ENABLED", raising=False)
    calls = []
    llm.fill_missing(TEXT, Document(), transport=fake("{}", calls))
    assert calls == []


def test_fills_only_values_that_are_on_the_page_and_marks_them(monkeypatch, tmp_path):
    monkeypatch.setenv("FDI_LLM_ENABLED", "1")
    calls = []
    doc = llm.fill_missing(TEXT, Document(), llm.Budget(ledger=tmp_path / "s.json"),
                           fake('{"doc_number": "INV-77", "seller_name": "Invented Traders", "total": "1,180.00"}', calls))
    assert doc.doc_number == "INV-77" and doc.total == 1180.0
    assert doc.seller_name is None                      # not on the page, so not accepted
    assert set(doc.inferred) == {"doc_number", "total"} and doc.extracted_by == "rules+llm"


def test_call_cap_stops_the_run(monkeypatch, tmp_path):
    monkeypatch.setenv("FDI_LLM_ENABLED", "1")
    budget, calls = llm.Budget(max_calls=2, ledger=tmp_path / "s.json"), []
    for _ in range(2):
        llm.fill_missing(TEXT, Document(), budget, fake("{}", calls))
    with pytest.raises(llm.BudgetExceeded):
        llm.fill_missing(TEXT, Document(), budget, fake("{}", calls))
    assert len(calls) == 2


def test_monthly_cap_is_checked_before_sending(monkeypatch, tmp_path):
    monkeypatch.setenv("FDI_LLM_ENABLED", "1")
    monkeypatch.setenv("FDI_LLM_BASE_URL", "https://api.example.com/v1")
    budget = llm.Budget(monthly_usd=0.001, usd_in=1000.0, usd_out=1000.0, ledger=tmp_path / "s.json")
    calls = []
    with pytest.raises(llm.BudgetExceeded):
        llm.fill_missing(TEXT, Document(), budget, fake("{}", calls))
    assert calls == []


def test_hosted_endpoint_without_prices_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("FDI_LLM_ENABLED", "1")
    monkeypatch.setenv("FDI_LLM_BASE_URL", "https://api.example.com/v1")
    with pytest.raises(llm.BudgetExceeded):
        llm.fill_missing(TEXT, Document(), llm.Budget(usd_in=0, usd_out=0, ledger=tmp_path / "s.json"), fake("{}", []))


def test_spend_is_recorded_per_month(tmp_path):
    b = llm.Budget(usd_in=2.0, usd_out=10.0, ledger=tmp_path / "s.json")
    b.record(1_000_000, 100_000)
    assert llm.Budget(ledger=tmp_path / "s.json").spent() == pytest.approx(3.0)


def test_key_never_appears_in_an_error(monkeypatch):
    def boom(req, timeout):
        raise OSError("401 for key sk-test-123456")
    monkeypatch.setattr(llm.urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError) as err:
        llm._post("https://api.example.com/v1/chat/completions", {}, "sk-test-123456")
    assert "sk-test-123456" not in str(err.value)
