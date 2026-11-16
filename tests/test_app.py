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
