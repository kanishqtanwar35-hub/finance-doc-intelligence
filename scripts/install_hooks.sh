#!/bin/sh
# Installs a pre-commit hook that blocks commits containing credentials.
set -e
hook="$(git rev-parse --git-dir)/hooks/pre-commit"
cat > "$hook" << 'HOOK'
#!/bin/sh
# On Windows, python3 is often a shortcut that only opens the Microsoft Store, so use the first one that runs.
for py in python3 python "py -3"; do
    if $py -c "" > /dev/null 2>&1; then
        exec $py scripts/check_secrets.py --staged
    fi
done
echo "Commit stopped: the secret check needs Python, and none was found." >&2
exit 1
HOOK
chmod +x "$hook"
echo "pre-commit secret check installed"
