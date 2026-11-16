"""Optional LLM assist for fields the rules could not read. OFF by default.

Design goals, in order:
  1. No surprise bills. A hard cap on calls per run and a monthly spend cap are
     enforced before any request is sent. The default endpoint is a local model
     server (Ollama), which costs nothing.
  2. No leaked keys. The key is read from the environment only, never written to
     disk, never logged, and scrubbed from error messages.
  3. No silent trust. Anything the model fills in is marked as inferred, so it is
     shown to a person and still passes through the arithmetic checks.

The measured results in the README are for the rule engine alone. This module is
not part of them.

Environment
  FDI_LLM_ENABLED=1            turn the assist on
  FDI_LLM_BASE_URL             OpenAI-compatible endpoint (default http://localhost:11434/v1)
  FDI_LLM_MODEL                model name (default llama3.1)
  FDI_LLM_API_KEY              only for hosted endpoints
  FDI_LLM_MAX_CALLS            calls allowed per run (default 20)
  FDI_LLM_MONTHLY_USD          spend allowed per calendar month (default 2.00)
  FDI_LLM_USD_PER_MTOK_IN/OUT  your provider's prices; required for hosted endpoints
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

from .parse import parse_date, parse_money
from .schema import Document

LEDGER = Path(os.environ.get("FDI_LEDGER", Path.home() / ".fdi" / "spend.json"))
ASKABLE = ["doc_number", "doc_date", "reference", "seller_name", "buyer_name", "subtotal", "total"]


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    """Refuses a call before it is made if it could take the run or the month over its cap."""

    def __init__(self, max_calls: int | None = None, monthly_usd: float | None = None,
                 usd_in: float | None = None, usd_out: float | None = None, ledger: Path | None = None):
        env = os.environ
        self.max_calls = int(env.get("FDI_LLM_MAX_CALLS", 20)) if max_calls is None else max_calls
        self.monthly_usd = float(env.get("FDI_LLM_MONTHLY_USD", 2.0)) if monthly_usd is None else monthly_usd
        self.usd_in = float(env.get("FDI_LLM_USD_PER_MTOK_IN", 0)) if usd_in is None else usd_in
        self.usd_out = float(env.get("FDI_LLM_USD_PER_MTOK_OUT", 0)) if usd_out is None else usd_out
        self.ledger = ledger or LEDGER
        self.calls = 0

    def _month(self) -> str:
        return time.strftime("%Y-%m")

    def spent(self) -> float:
        try:
            return float(json.loads(self.ledger.read_text()).get(self._month(), 0.0))
        except (OSError, ValueError):
            return 0.0

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.usd_in + tokens_out * self.usd_out) / 1_000_000

    def check(self, tokens_in: int, max_tokens_out: int) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"call cap reached ({self.max_calls} per run)")
        worst = self.cost(tokens_in, max_tokens_out)
        if self.spent() + worst > self.monthly_usd:
            raise BudgetExceeded(f"monthly cap of ${self.monthly_usd:.2f} would be exceeded")

    def record(self, tokens_in: int, tokens_out: int) -> None:
        self.calls += 1
        try:
            data = json.loads(self.ledger.read_text())
        except (OSError, ValueError):
            data = {}
        data[self._month()] = round(float(data.get(self._month(), 0.0)) + self.cost(tokens_in, tokens_out), 6)
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(json.dumps(data))


def enabled() -> bool:
    return os.environ.get("FDI_LLM_ENABLED") == "1"


def _is_local(url: str) -> bool:
    host = url.split("//", 1)[-1].split("/", 1)[0].split(":")[0]
    return host in ("localhost", "127.0.0.1", "[::1]")


def _post(url: str, payload: dict, key: str | None) -> dict:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())
    except Exception as exc:  # never let the key travel inside an error message
        msg = str(exc).replace(key, "***") if key else str(exc)
        raise RuntimeError(f"LLM request failed: {msg}") from None


def fill_missing(page_text: str, doc: Document, budget: Budget | None = None, transport=_post) -> Document:
    """Ask the model only for fields the rules left empty. Returns the same document."""
    missing = [f for f in ASKABLE if getattr(doc, f) is None]
    if not enabled() or not missing:
        return doc
    base = os.environ.get("FDI_LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/")
    key = os.environ.get("FDI_LLM_API_KEY") or None
    budget = budget or Budget()
    if not _is_local(base) and (budget.usd_in <= 0 or budget.usd_out <= 0):
        raise BudgetExceeded("hosted endpoint without prices set: refusing to call, spend could not be capped")
    prompt = ("Read this accounting document and return JSON with exactly these keys: "
              + ", ".join(missing) + ". Use null when a value is not printed. Dates as YYYY-MM-DD. "
              "Amounts as plain numbers. Do not guess.\n\n" + page_text[:6000])
    tokens_in, max_out = len(prompt) // 3, 300
    budget.check(tokens_in, max_out)
    out = transport(f"{base}/chat/completions", dict(
        model=os.environ.get("FDI_LLM_MODEL", "llama3.1"), temperature=0, max_tokens=max_out,
        response_format={"type": "json_object"}, messages=[{"role": "user", "content": prompt}]), key)
    usage = out.get("usage", {})
    budget.record(usage.get("prompt_tokens", tokens_in), usage.get("completion_tokens", max_out))
    try:
        answer = json.loads(out["choices"][0]["message"]["content"])
    except (KeyError, IndexError, ValueError, TypeError):
        return doc
    for f in missing:
        v = answer.get(f) if isinstance(answer, dict) else None
        if v in (None, ""):
            continue
        if f == "doc_date":
            v = parse_date(str(v))
        elif f in ("subtotal", "total"):
            v = parse_money(str(v))
        else:
            v = str(v).strip()
            if v.casefold() not in page_text.casefold():
                continue  # the model may only return text that is actually on the page
        if v is not None:
            setattr(doc, f, v)
            doc.inferred.append(f)
            doc.extracted_by = "rules+llm"
    return doc
