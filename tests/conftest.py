import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def corpus(tmp_path_factory):
    """A small digital-only corpus (no OCR needed), generated fresh for the test run."""
    out = tmp_path_factory.mktemp("corpus")
    subprocess.run([sys.executable, "generate.py", "--out", str(out), "--scale", "0.2", "--scan-share", "0", "--seed-base", "7"],
                   cwd=ROOT / "synth", check=True, capture_output=True)
    return out


@pytest.fixture(scope="session")
def load(corpus):
    from fdi.text import load_page

    cache = {}

    def _load(split):
        if split not in cache:
            truths = json.loads((corpus / split / "truth.json").read_text())
            cache[split] = (truths, [load_page(corpus / t["file"]) for t in truths])
        return cache[split]
    return _load
