#!/usr/bin/env bash
# Verify or restore a Kaksha backup made by deploy/backup.sh.
#
#   deploy/restore.sh FILE                 verify only (default, changes nothing)
#   deploy/restore.sh --restore FILE       restore, after a pre-restore copy and a typed confirmation
#   deploy/restore.sh --restore --yes FILE no prompt (scripts); the pre-restore copy is still made
#
# FILE is db-*.sqlite3.gz (database) or media-*.tar.gz (uploads); detected from its name.
# Verify unpacks into a temp folder, runs PRAGMA integrity_check and lists row counts.
# Restore NEVER overwrites without first saving the current data to
# $BACKUP_DIR/pre-restore/. Stop traffic first if you can (maintenance), the app is restarted at the end.
#
# Settings: APP_ROOT, DB_PATH, MEDIA_DIR, BACKUP_DIR, PYTHON (same meanings as backup.sh).
set -uo pipefail
umask 077

APP_ROOT="${APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DB_PATH="${DB_PATH:-$APP_ROOT/db.sqlite3}"
MEDIA_DIR="${MEDIA_DIR:-$APP_ROOT/media}"
BACKUP_DIR="${BACKUP_DIR:-$APP_ROOT/backups/scheduled}"

MODE=verify; YES=0; FILE=""
for a in "$@"; do
  case "$a" in
    --restore) MODE=restore;;
    --yes) YES=1;;
    -h|--help) sed -n 2,13p "$0"; exit 0;;
    -*) echo "unknown option: $a" >&2; exit 64;;
    *) FILE="$a";;
  esac
done
[ -n "$FILE" ] || { echo "usage: restore.sh [--restore [--yes]] FILE" >&2; exit 64; }
[ -f "$FILE" ] || { echo "ERROR: file not found: $FILE" >&2; exit 1; }

if [ -z "${PYTHON:-}" ]; then
  if [ -n "${VENV:-}" ] && [ -x "$VENV/bin/python" ]; then PYTHON="$VENV/bin/python"
  else
    name="$(basename "$APP_ROOT")"
    cand="$(ls -d "$HOME"/virtualenv/"$name"/*/ 2>/dev/null | sort -V | tail -n1 || true)"
    if [ -n "$cand" ] && [ -x "${cand%/}/bin/python" ]; then PYTHON="${cand%/}/bin/python"; else PYTHON="$(command -v python3 || true)"; fi
  fi
fi
[ -n "$PYTHON" ] && [ -x "$PYTHON" ] || { echo "ERROR: no python found (set PYTHON=)" >&2; exit 1; }

gzip -t "$FILE" 2>/dev/null || { echo "ERROR: $FILE is not a valid gzip file" >&2; exit 1; }
TMP="$(mktemp -d "${TMPDIR:-/tmp}/kaksha-restore.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
base="$(basename "$FILE")"

confirm() {  # prompt text
  [ "$YES" = "1" ] && return 0
  echo "$1"
  printf 'Type RESTORE to continue: '
  read -r ans
  [ "$ans" = "RESTORE" ] || { echo "Cancelled. Nothing was changed."; exit 1; }
}
stamp="$(date '+%Y%m%d-%H%M%S')"

case "$base" in
db-*.sqlite3.gz)
  gzip -dc "$FILE" > "$TMP/db.sqlite3" || { echo "ERROR: cannot decompress" >&2; exit 1; }
  "$PYTHON" - "$TMP/db.sqlite3" <<'PYEOF' || { echo "ERROR: backup failed verification, nothing was changed" >&2; exit 1; }
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
r = c.execute("PRAGMA integrity_check").fetchall()
if r != [("ok",)]:
    print("integrity_check:", r[:5]); sys.exit(1)
tables = [t for (t,) in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' order by 1")]
if not tables:
    print("backup contains no tables"); sys.exit(1)
print("integrity_check: ok;", len(tables), "tables")
for t in ("auth_user", "tenants_organization", "academics_student"):
    if t in tables:
        print(f"  {t}: {c.execute(f'select count(*) from {t}').fetchone()[0]} rows")
PYEOF
  if [ "$MODE" = verify ]; then echo "VERIFY OK (nothing was changed). To restore: restore.sh --restore $FILE"; exit 0; fi

  confirm "This REPLACES the live database $DB_PATH with $base. Everything entered since that backup is lost."
  mkdir -p "$BACKUP_DIR/pre-restore"; chmod 700 "$BACKUP_DIR/pre-restore" 2>/dev/null || true
  if [ -f "$DB_PATH" ]; then
    pre="$BACKUP_DIR/pre-restore/db-before-restore-$stamp.sqlite3"
    "$PYTHON" - "$DB_PATH" "$pre" <<'PYEOF' || { echo "ERROR: could not save the current database; aborting, nothing changed" >&2; exit 1; }
import sqlite3, sys
s = sqlite3.connect(sys.argv[1]); d = sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()
PYEOF
    chmod 600 "$pre"; echo "Current database saved to: $pre"
  fi
  cp "$TMP/db.sqlite3" "$DB_PATH.restoring" && chmod 600 "$DB_PATH.restoring" \
    && rm -f "$DB_PATH-wal" "$DB_PATH-shm" && mv "$DB_PATH.restoring" "$DB_PATH" \
    || { echo "ERROR: restore failed; your previous database is at ${pre:-(none existed)}" >&2; exit 1; }
  echo "Database restored from $base."
  ;;
media-*.tar.gz)
  mkdir -p "$TMP/x"
  tar -xzf "$FILE" -C "$TMP/x" || { echo "ERROR: cannot unpack archive" >&2; exit 1; }
  [ -n "$(ls -A "$TMP/x")" ] || { echo "ERROR: archive is empty" >&2; exit 1; }
  count="$(find "$TMP/x" -type f | wc -l | tr -d ' ')"
  echo "archive ok: $count files"
  if [ "$MODE" = verify ]; then echo "VERIFY OK (nothing was changed). To restore: restore.sh --restore $FILE"; exit 0; fi

  confirm "This REPLACES the media folder $MEDIA_DIR with $base."
  mkdir -p "$BACKUP_DIR/pre-restore"; chmod 700 "$BACKUP_DIR/pre-restore" 2>/dev/null || true
  if [ -d "$MEDIA_DIR" ]; then
    pre="$BACKUP_DIR/pre-restore/media-before-restore-$stamp.tar.gz"
    tar -czf "$pre" -C "$(dirname "$MEDIA_DIR")" "$(basename "$MEDIA_DIR")" || { echo "ERROR: could not save current media; aborting" >&2; exit 1; }
    chmod 600 "$pre"; echo "Current media saved to: $pre"
    mv "$MEDIA_DIR" "$MEDIA_DIR.old-$stamp" || { echo "ERROR: cannot move current media aside" >&2; exit 1; }
  fi
  top="$(ls -1 "$TMP/x" | head -n1)"
  mv "$TMP/x/$top" "$MEDIA_DIR" || { echo "ERROR: restore failed; previous media is at $MEDIA_DIR.old-$stamp" >&2; exit 1; }
  rm -rf "$MEDIA_DIR.old-$stamp"
  echo "Media restored from $base."
  ;;
*)
  echo "ERROR: unrecognised file name (expected db-*.sqlite3.gz or media-*.tar.gz)" >&2; exit 1;;
esac

mkdir -p "$APP_ROOT/tmp" && touch "$APP_ROOT/tmp/restart.txt"
echo "App restart requested. Check /health/ and log in."
