import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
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
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, encoding="utf-8").stdout.split("\0")
    if any(listed):  # the files git tracks: exactly what would be pushed
        files = [str(ROOT / f) for f in listed if f]
    else:            # not a git checkout: walk the tree, skipping environments and generated data
        skip = {".git", ".venv", "venv", "data", "__pycache__", "node_modules"}
        files = [str(p) for p in ROOT.rglob("*") if p.is_file() and not skip & set(p.relative_to(ROOT).parts)]
    assert scan(files) == []


KEY_LINE = ('API_KEY = "sk-' + "a" * 30 + '"\n').encode()


def _throwaway_repo(folder):
    """A new git repository that contains only this project's scripts."""
    shutil.copytree(ROOT / "scripts", folder / "scripts", ignore=shutil.ignore_patterns("__pycache__"))

    def git(*args, **options):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        return subprocess.run(["git", *who, *args], cwd=folder, capture_output=True, text=True, **options)
    git("init", "-q", check=True)
    git("add", ".", check=True)
    git("commit", "-qm", "base", check=True)
    return git


def _staged_check(folder):
    return subprocess.run([sys.executable, "scripts/check_secrets.py", "--staged"], cwd=folder, capture_output=True, text=True)


@pytest.mark.parametrize("name, committed, left_in_folder", [
    ("my notes.py", KEY_LINE, None),                                  # a space in the name
    ("\u0928\u094b\u091f.py", KEY_LINE, None),                            # a name in Hindi
    ("conf.py", KEY_LINE, b"API_KEY = ''\n"),                         # removed from the folder, not from the commit
    ("notes.txt", KEY_LINE.decode().encode("utf-16"), None),          # how Windows PowerShell can save text
    ("gemini.txt", b"AQ." + b"a" * 40, None),                         # Google's newer key format
])
def test_staged_check_reads_what_is_being_committed(tmp_path, name, committed, left_in_folder):
    git = _throwaway_repo(tmp_path)
    assert _staged_check(tmp_path).returncode == 0
    (tmp_path / name).write_bytes(committed)
    git("add", name, check=True)
    if left_in_folder is not None:
        (tmp_path / name).write_bytes(left_in_folder)
    run = _staged_check(tmp_path)
    assert run.returncode == 1 and "BLOCKED" in run.stdout


def test_staged_check_covers_a_key_added_while_renaming(tmp_path):
    git = _throwaway_repo(tmp_path)
    (tmp_path / "old.py").write_bytes(b"x = 1\n" * 20)
    git("add", "old.py", check=True)
    git("commit", "-qm", "add", check=True)
    git("mv", "old.py", "new.py", check=True)
    (tmp_path / "new.py").write_bytes(b"x = 1\n" * 20 + KEY_LINE)
    git("add", "new.py", check=True)
    assert "new.py:21" in _staged_check(tmp_path).stdout


@pytest.mark.skipif(not shutil.which("sh"), reason="needs sh, which comes with Git Bash on Windows")
def test_hook_skips_a_python3_that_does_not_run(tmp_path):
    git = _throwaway_repo(tmp_path)
    programs = tmp_path / ".git" / "programs"
    programs.mkdir()
    (programs / "python3").write_bytes(b"#!/bin/sh\nexit 49\n")        # what the Microsoft Store shortcut does
    (programs / "python").write_bytes(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n'.encode())
    for program in programs.iterdir():
        program.chmod(0o755)
    env = {**os.environ, "PATH": str(programs) + os.pathsep + os.environ["PATH"]}
    subprocess.run(["sh", "scripts/install_hooks.sh"], cwd=tmp_path, capture_output=True, check=True)

    (tmp_path / "ok.py").write_bytes(b"x = 1\n")
    git("add", "ok.py", check=True)
    assert git("commit", "-qm", "harmless", env=env).returncode == 0
    (tmp_path / "leak.py").write_bytes(KEY_LINE)
    git("add", "leak.py", check=True)
    stopped = git("commit", "-qm", "leak", env=env)
    assert stopped.returncode != 0 and "leak.py" in stopped.stdout + stopped.stderr
