#!/usr/bin/env bash
# Post-deploy steps for the Kaksha API on cPanel. Safe to run repeatedly.
#
#   APP_ROOT  where the code lives            (default: the folder above this script)
#   VENV      the Python virtualenv to use    (default: auto-detect cPanel's
#             ~/virtualenv/<app folder name>/<python version>, newest version)
#
# Needs: a production .env in APP_ROOT (never deployed, create it by hand from
# .env.production.example) and the Python App created in cPanel first.
set -euo pipefail

APP_ROOT="${APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$APP_ROOT"
say() { printf '\n==> %s\n' "$*"; }

if [ -z "${VENV:-}" ]; then
  name="$(basename "$APP_ROOT")"
  VENV="$(ls -d "$HOME"/virtualenv/"$name"/*/ 2>/dev/null | sort -V | tail -n1 || true)"
  VENV="${VENV%/}"
fi
if [ -z "$VENV" ] || [ ! -x "$VENV/bin/python" ]; then
  echo "ERROR: no Python virtualenv found for $APP_ROOT." >&2
  echo "Create the app in cPanel > Setup Python App (application root: $(basename "$APP_ROOT")) or set VENV=/path/to/venv." >&2
  exit 1
fi
PY="$VENV/bin/python"
echo "Using $("$PY" --version) from $VENV"

if [ ! -f .env ]; then
  echo "ERROR: $APP_ROOT/.env is missing. Create it from .env.production.example (it is never deployed)." >&2
  exit 1
fi

say "Installing dependencies"
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet -r requirements.txt

say "Backing up the database (kept: last 10)"
mkdir -p backups && chmod 700 backups
if [ -f db.sqlite3 ]; then
  "$PY" - <<'PYEOF'
import datetime, glob, os, sqlite3
dst_path = f"backups/db-{datetime.datetime.now():%Y%m%d-%H%M%S}.sqlite3"
src = sqlite3.connect("db.sqlite3")
dst = sqlite3.connect(dst_path)
src.backup(dst)  # consistent copy even if the site is being used
dst.close(); src.close()
os.chmod(dst_path, 0o600)
for old in sorted(glob.glob("backups/db-*.sqlite3"))[:-10]:
    os.remove(old)
print("backup written:", dst_path)
PYEOF
else
  echo "no db.sqlite3 yet (first deploy): nothing to back up"
fi

say "Django system check"
"$PY" manage.py check
"$PY" manage.py check --deploy || echo "WARNING: 'check --deploy' reported the issues above. Review them (webhook secrets, HTTPS settings)."

say "Applying migrations"
"$PY" manage.py migrate --noinput

# The database holds student and parent data: owner-only access.
[ -f db.sqlite3 ] && chmod 600 db.sqlite3

say "Syncing results of published exams (safe to repeat; a failure never blocks the deploy)"
"$PY" manage.py sync_exam_results || echo "WARNING: sync_exam_results failed; run it by hand later."

say "Collecting static files"
"$PY" manage.py collectstatic --noinput

say "Restarting the app (Passenger)"
mkdir -p tmp && touch tmp/restart.txt
echo "Deploy finished."
