#!/bin/bash
# Linting script - run before pushing to catch CI failures

set -e

if [[ $# -eq 0 ]]; then
    python -m ruff check .
    python -m ruff format . --check
elif [[ $# -eq 1 && $1 == --fix ]]; then
    python -m ruff check . --fix
    python -m ruff format .
else
    echo "Usage: scripts/lint.sh [--fix]" >&2
    exit 2
fi

python scripts/telegram_ratchet.py

# Reads your private list from ~/.config/storydump/private-identifiers.txt; without one it says so and passes.
# It reads this branch's commit messages since origin/main too, as CI reads a pull request's.
commits=()
changelog=()
if git rev-parse --verify --quiet origin/main > /dev/null; then
    commits=(--commits origin/main..HEAD)
    changelog=(--base origin/main)
else
    echo "No origin/main. Checking fragment format only and skipping commit messages." >&2
fi
python scripts/changelog_fragments.py check "${changelog[@]}"
echo "🔒 Checking the public record..."
python scripts/public_record.py "${commits[@]}" || {
    echo "❌ A file or commit message names a private identifier. Write a placeholder instead (AGENTS.md › The record)."
    exit 1
}

echo "✅ All checks passed!"
