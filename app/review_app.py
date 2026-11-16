"""Review screen: upload documents, see what was read and what failed a check,
correct a field, and let the system learn the label it missed.

    pip install -e ".[app]"
    streamlit run app/review_app.py
"""
from __future__ import annotations

import pickle
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from fdi.learn import learn
from fdi.pipeline import process_pages
from fdi.schema import HEADER_FIELDS
from fdi.text import load_page
from fdi.vocab import Vocab

LEARNED = Path("learned_aliases.json")
STORE = Path("verified")

st.set_page_config(page_title="Finance Document Intelligence", layout="wide")
st.title("Finance Document Intelligence")
st.caption("Classify, extract and check invoices, quotations, purchase orders and credit notes.")

uploads = st.file_uploader("Drop PDF documents here", type="pdf", accept_multiple_files=True)
if uploads:
    names = tuple((u.name, u.size) for u in uploads)
    if st.session_state.get("names") != names:
        pages = []
        with tempfile.TemporaryDirectory() as td:
            for u in uploads:
                path = Path(td) / u.name
                path.write_bytes(u.getvalue())
                page = load_page(path)
                page.path = u.name
                pages.append(page)
        st.session_state.update(names=names, pages=pages)

pages = st.session_state.get("pages", [])
if not pages:
    st.info("Nothing loaded yet. Generate samples with `python synth/generate.py --out data --scale 0.1`.")
    st.stop()

vocab = Vocab(LEARNED)
results = process_pages(pages, vocab)
errors = sum(bool(r.errors()) for r in results)
clean = sum(not r.flags for r in results)
a, b, c, d = st.columns(4)
a.metric("Documents", len(results))
b.metric("Passed every check", clean)
c.metric("With errors", errors)
d.metric("Labels learned so far", vocab.count_learned())

table = pd.DataFrame([{
    "File": r.doc.source, "Type": r.doc.doc_type, "Number": r.doc.doc_number, "Date": r.doc.doc_date,
    "Seller": r.doc.seller_name, "Total": r.doc.total,
    "Status": "Error" if r.errors() else ("Review" if r.flags else "OK"),
    "Findings": "; ".join(f.message for f in r.flags)} for r in results])
st.dataframe(table, width="stretch", hide_index=True)

st.subheader("Correct a document")
pick = st.selectbox("Document", range(len(results)), format_func=lambda i: results[i].doc.source)
res = results[pick]
for f in res.flags:
    (st.error if f.severity == "error" else st.warning)(f.message)
current = res.doc.model_dump(mode="json")
with st.form("correction"):
    cols = st.columns(3)
    edited = {}
    for i, field in enumerate(HEADER_FIELDS):
        value = current[field]
        edited[field] = cols[i % 3].text_input(field, "" if value is None else str(value))
    lines = st.data_editor(pd.DataFrame(current["line_items"]), num_rows="dynamic", width="stretch")
    saved = st.form_submit_button("Save correction and learn")
if saved:
    truth = dict(current)
    for field, text in edited.items():
        text = text.strip()
        truth[field] = (float(text.replace(",", "")) if field in ("subtotal", "cgst", "sgst", "igst", "total") and text
                        else (text or None))
    truth["line_items"] = [{k: (None if pd.isna(v) else v) for k, v in row.items()} for row in lines.to_dict("records")]
    STORE.mkdir(exist_ok=True)
    verified = [pickle.loads(p.read_bytes()) for p in sorted(STORE.glob("*.pkl"))]
    log: list = []
    learn([(pages[pick], truth)], vocab, verified, log)
    (STORE / f"{Path(res.doc.source).stem}.pkl").write_bytes(pickle.dumps((pages[pick], truth)))
    vocab.save()
    if log:
        st.success("Learned: " + ", ".join(f"'{e['alias']}' as {e['kind']}" for e in log))
    else:
        st.info("Saved. No new label was needed, or the proposed label failed the regression gate.")
    st.rerun()
