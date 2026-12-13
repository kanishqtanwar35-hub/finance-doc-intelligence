"""Month-end screen: match bills, the purchase register and GSTR-2B without using the command line.

    pip install -e ".[app]"
    streamlit run app/reconcile_app.py --browser.gatherUsageStats false
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from fdi.workflow import run

st.set_page_config(page_title="GSTR-2B reconciliation", layout="wide")
st.title("Bills, books and GSTR-2B")
st.caption("Everything is read on this computer. Nothing is uploaded.")

left, right = st.columns(2)
books = left.file_uploader("Purchase register (.xlsx or .csv)", type=["xlsx", "csv"], accept_multiple_files=True)
portal = right.file_uploader("GSTR-2B from the GST portal (Excel or JSON)", type=["xlsx", "json"], accept_multiple_files=True)
bills = left.file_uploader("Bills (PDF, optional)", type="pdf", accept_multiple_files=True)
gstin = right.text_input("Client's GSTIN (optional)", help="Catches bills made out to someone else. Read from the file when GSTR-2B is JSON.")
tolerance = right.number_input("Ignore differences up to (rupees)", 0.0, 100.0, 1.0)

if st.button("Match", type="primary", disabled=not (books and portal)):
    with tempfile.TemporaryDirectory() as td, st.spinner("Reading and matching"):
        def save(files, folder):
            (Path(td) / folder).mkdir()
            out = []
            for f in files:
                out.append(Path(td) / folder / Path(f.name).name)
                out[-1].write_bytes(f.getvalue())
            return out

        try:
            res = run(save(books, "books"), save(portal, "portal"), save(bills, "bills") if bills else None, client_gstin=gstin.strip() or None,
                      tolerance=tolerance)
            res.save_excel(Path(td) / "out.xlsx")
            st.session_state["done"] = (res, (Path(td) / "out.xlsx").read_bytes())
        except ValueError as exc:
            st.session_state.pop("done", None)
            st.error(str(exc))

if "done" in st.session_state:
    res, workbook = st.session_state["done"]
    counts = res.counts()
    for col, (status, n) in zip(st.columns(len(counts)), counts.items()):
        col.metric(status, n)
    for line in res.about:
        st.caption(line)
    table = pd.DataFrame([{"Who acts": g.fix, "Status": g.status, "Supplier": g.lead.name, "Number": g.lead.number, "Date": g.lead.date,
                           "Tax to resolve": g.at_stake, "What to do": g.action, "Details": "; ".join(g.notes)}
                          for g in res.groups if g.status != "Matched" or g.action])
    if table.empty:
        st.success("Everything matches.")
    else:
        st.dataframe(table, width="stretch", hide_index=True)
    a, b = st.columns(2)
    a.download_button("Download the workbook", workbook, "reconciliation.xlsx")
    if res.ready:
        b.download_button(f"Download {len(res.ready)} Tally entries (.xml)", res.tally_xml(), "tally_purchases.xml")
        b.caption("Import into a test company first. These ledgers must exist in Tally: " + ", ".join(res.ledgers_needed()))
    if res.held:
        b.caption(f"{len(res.held)} unbooked bills were held back. The Tally_Entries sheet gives the reasons.")
