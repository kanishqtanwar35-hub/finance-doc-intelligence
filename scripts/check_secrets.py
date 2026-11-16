"""Fail if anything that looks like a credential is about to be committed.

Runs as a pre-commit hook (scripts/install_hooks.sh) and in CI. It scans the files
git tracks or has staged; pass paths to scan those instead.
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
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "Hugging Face token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    "hard-coded secret": re.compile(r"""(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*["'][^"'\s]{12,}["']"""),
}
FORBIDDEN_NAMES = re.compile(r"(^|/)(\.env(\..+)?|.*\.pem|.*\.key|secrets.*\.json)$")
ALLOWED_NAMES = {".env.example"}
SKIP_SUFFIX = {".pdf", ".png", ".jpg", ".pkl", ".xlsx", ".zip"}


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True).stdout
    return [f for f in out.splitlines() if f]


def scan(paths: list[str]) -> list[str]:
    problems = []
    for name in paths:
        p = Path(name)
        if p.name not in ALLOWED_NAMES and FORBIDDEN_NAMES.search(name.replace("\\", "/")):
            problems.append(f"{name}: this kind of file must not be committed")
            continue
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file():
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if "secret-scan: allow" in line:
                continue
            for label, rx in PATTERNS.items():
                if rx.search(line):
                    problems.append(f"{name}:{lineno}: looks like a {label}")
    return problems


if __name__ == "__main__":
    found = scan(sys.argv[1:] or tracked())
    for f in found:
        print("BLOCKED", f)
    if found:
        print("\nRemove the value, keep it in your local .env, and rotate the key if it was ever pushed.")
    sys.exit(1 if found else 0)
