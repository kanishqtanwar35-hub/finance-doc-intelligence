"""Data model shared by the extractor, validator, evaluator and exporter."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

DocType = Literal["invoice", "quotation", "purchase_order", "credit_note", "unknown"]

HEADER_FIELDS = [
    "doc_type", "doc_number", "doc_date", "reference",
    "seller_name", "seller_gstin", "buyer_name", "buyer_gstin",
    "subtotal", "cgst", "sgst", "igst", "total",
]
LINE_FIELDS = ["description", "hsn", "qty", "rate", "amount", "gst_rate"]
MONEY_FIELDS = {"subtotal", "cgst", "sgst", "igst", "total", "rate", "amount"}
TAX_FIELDS = {"cgst", "sgst", "igst"}


class LineItem(BaseModel):
    description: Optional[str] = None
    hsn: Optional[str] = None
    qty: Optional[float] = None
    rate: Optional[float] = None
    amount: Optional[float] = None
    gst_rate: Optional[float] = None  # percent, e.g. 18.0


class Document(BaseModel):
    source: str = ""
    doc_type: DocType = "unknown"
    doc_number: Optional[str] = None
    doc_date: Optional[date] = None
    reference: Optional[str] = None
    seller_name: Optional[str] = None
    seller_gstin: Optional[str] = None
    buyer_name: Optional[str] = None
    buyer_gstin: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    total: Optional[float] = None
    # Document-level tax rates read from labels such as "CGST @ 9%".
    cgst_rate: Optional[float] = None
    sgst_rate: Optional[float] = None
    igst_rate: Optional[float] = None
    round_off: Optional[float] = None
    extracted_by: str = "rules"  # "rules", "rules+ocr" or "llm"
    # Fields filled by a structural fallback instead of a recognised label; these go to review.
    inferred: list[str] = Field(default_factory=list)


class Flag(BaseModel):
    rule: str
    severity: Literal["error", "warning"] = "error"
    message: str
    field: Optional[str] = None
    line: Optional[int] = None  # 1-based line item number
