#!/bin/sh
# Installs a pre-commit hook that blocks commits containing credentials.
set -e
hook="$(git rev-parse --git-dir)/hooks/pre-commit"
cat > "$hook" << 'HOOK'
#!/bin/sh
files=$(git diff --cached --name-only --diff-filter=ACM)
[ -z "$files" ] && exit 0
exec python3 scripts/check_secrets.py $files
HOOK
chmod +x "$hook"
echo "pre-commit secret check installed"
