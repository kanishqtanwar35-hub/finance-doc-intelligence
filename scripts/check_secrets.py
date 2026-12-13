"""Fail if anything that looks like a credential is about to be committed.

The pre-commit hook (scripts/install_hooks.sh) runs this with --staged, which reads the exact
content being committed. That can differ from the copy in the folder. CI runs it with no
arguments, which reads every file git tracks or could add. Pass paths to scan those instead.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "API key (sk-...)": re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "Google API key": re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{35}|AQ\.[0-9A-Za-z_\-]{30,})"),
    "Hugging Face token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    "hard-coded secret": re.compile(r"""(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*["'][^"'\s]{12,}["']"""),
}
FORBIDDEN_NAMES = re.compile(r"(^|/)(\.env(\..+)?|.*\.pem|.*\.key|secrets.*\.json)$")
ALLOWED_NAMES = {".env.example"}
SKIP_SUFFIX = {".pdf", ".png", ".jpg", ".pkl", ".xlsx", ".zip"}


def _git(*args: str) -> bytes:
    try:
        return subprocess.run(["git", *args], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"The secret check could not run git, so nothing was checked: {exc}")


def _names(listing: bytes) -> list[str]:
    """Split git's -z output. Without -z, git rewrites names that contain non-English letters."""
    return [n for n in listing.decode("utf-8", "surrogateescape").split("\0") if n]


def tracked() -> list[str]:
    return _names(_git("ls-files", "--cached", "--others", "--exclude-standard", "-z"))


def staged() -> list[str]:
    # --no-renames lists a renamed file as a new one, so an edit made while renaming is checked.
    return _names(_git("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=ACMT", "-z"))


def _from_folder(name: str) -> bytes | None:
    try:
        return Path(name).read_bytes() if Path(name).is_file() else None
    except OSError:
        return None


def _from_commit(name: str) -> bytes:
    return _git("show", f":{name}")


def scan(paths: list[str], read=_from_folder) -> list[str]:
    problems = []
    for name in paths:
        p = Path(name)
        if p.name not in ALLOWED_NAMES and FORBIDDEN_NAMES.search(name.replace("\\", "/")):
            problems.append(f"{name}: this kind of file must not be committed")
            continue
        if p.suffix.lower() in SKIP_SUFFIX:
            continue
        raw = read(name)
        if raw is None:
            continue
        # Windows PowerShell can save text as UTF-16, which puts a zero byte next to every letter.
        text = raw.replace(b"\0", b"").decode("utf-8", "ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if "secret-scan: allow" in line:
                continue
            for label, rx in PATTERNS.items():
                if rx.search(line):
                    problems.append(f"{name}:{lineno}: looks like a {label}")
    return problems


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")       # a file name must never crash the report
    args = sys.argv[1:]
    found = scan(staged(), _from_commit) if args == ["--staged"] else scan(args or tracked())
    for f in found:
        print("BLOCKED", f)
    if found:
        print("\nRemove the value, keep it in your local .env, and rotate the key if it was ever pushed.")
    sys.exit(1 if found else 0)
