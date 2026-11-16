import subprocess
import sys
from pathlib import Path

from openpyxl import load_workbook

from fdi.export import to_excel
from fdi.pipeline import process_pages
from fdi.vocab import Vocab

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_secrets import scan  # noqa: E402


def test_excel_export_has_all_sheets_and_real_numbers(load, tmp_path):
    truths, pages = load("test_core")
    results = process_pages(pages[:6], Vocab())
    out = tmp_path / "out.xlsx"
    to_excel(results, out)
    wb = load_workbook(out)
    assert wb.sheetnames == ["Summary", "Documents", "Line_Items", "Flags"]
    assert isinstance(wb["Documents"]["N2"].value, (int, float))       # totals are numbers, not text
    assert str(wb["Line_Items"]["I2"].value).startswith("=")           # the cross-check is a live formula


def test_command_line_processes_a_folder(corpus, tmp_path):
    out = tmp_path / "r.json"
    run = subprocess.run([sys.executable, "-m", "fdi", "process", str(corpus / "test_core"), "--json", str(out),
                          "--learned", str(tmp_path / "l.json")], capture_output=True, text=True)
    assert run.returncode == 0 and out.exists() and "invoice" in run.stdout


def test_secret_scanner_blocks_keys_and_env_files(tmp_path):
    leak = tmp_path / "settings.py"
    leak.write_text('API_KEY = "sk-' + "a" * 30 + '"\n')
    env = tmp_path / ".env"
    env.write_text("FDI_LLM_API_KEY=whatever\n")
    clean = tmp_path / "ok.py"
    clean.write_text('key = os.environ.get("FDI_LLM_API_KEY")\n')
    assert scan([str(leak)]) and scan([str(env)])
    assert scan([str(clean)]) == []


def test_this_repository_has_no_secrets():
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if listed:  # the files git tracks: exactly what would be pushed
        files = [str(ROOT / f) for f in listed]
    else:       # not a git checkout: walk the tree, skipping environments and generated data
        skip = {".git", ".venv", "venv", "data", "__pycache__", "node_modules"}
        files = [str(p) for p in ROOT.rglob("*") if p.is_file() and not skip & set(p.relative_to(ROOT).parts)]
    assert scan(files) == []
