#!/usr/bin/env bash
# Blocks staged ADDED lines that look like credentials. Add "allow-secret" on the line for a deliberate fake.
pattern='(-----BEGIN ([A-Z]+ )?PRIVATE KEY-----|AKIA[0-9A-Z]{16}|AC[0-9a-f]{32}|SK[0-9a-f]{32}|rzp_(live|test)_[A-Za-z0-9]{10,}|gh[pousr]_[A-Za-z0-9]{36}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|sk-[A-Za-z0-9]{32,})'
hits=$(git diff --cached -U0 --no-color -- . ':!*.lock' ':!package-lock.json' | grep -E '^\+[^+]' | grep -E "$pattern" | grep -v 'allow-secret' || true)
if [ -n "$hits" ]; then
  echo "pre-commit: possible secret in staged changes (add 'allow-secret' on the line if it is a fake):"
  echo "$hits" | cut -c1-120
  exit 1
fi
