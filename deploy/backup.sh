#!/usr/bin/env bash
# Scheduled backup of the Kaksha SQLite database and media folder. Cron-safe.
#
#   deploy/backup.sh
#
# Settings (environment variables, all optional):
#   APP_ROOT      code folder                    (default: folder above this script)
#   DB_PATH       SQLite file                    (default: $APP_ROOT/db.sqlite3)
#   MEDIA_DIR     uploads folder                 (default: $APP_ROOT/media)
#   BACKUP_DIR    where backups go               (default: $APP_ROOT/backups/scheduled)
#   LOG_FILE      log file                       (default: $BACKUP_DIR/backup.log)
#   PYTHON        python used for the online backup (default: $VENV/bin/python, else
#                 the newest ~/virtualenv/<app>/*/bin/python, else python3)
#   KEEP_DAILY    daily copies to keep           (default: 14)
#   KEEP_WEEKLY   weekly copies to keep          (default: 8)
#   WEEKLY_DAY    weekday that also makes the weekly copy, 1=Mon..7=Sun (default: 7)
#   OFFSITE_HOOK  optional executable run after a good local backup, called as
#                 `$OFFSITE_HOOK <BACKUP_DIR>`. See DEPLOYMENT_CPANEL.md for an rsync/rclone example.
#
# Layout:  $BACKUP_DIR/daily/{db,media}-YYYYmmdd-HHMMSS.{sqlite3,tar}.gz
#          $BACKUP_DIR/weekly/...   $BACKUP_DIR/LAST_BACKUP_OK (touched on success; /health/ reads it)
#
# Exit codes: 0 ok, 1 backup failed, 2 another backup is running, 3 local backup ok but the
# off-site hook failed. Anything non-zero means: look at the log.
set -uo pipefail
umask 077

APP_ROOT="${APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DB_PATH="${DB_PATH:-$APP_ROOT/db.sqlite3}"
MEDIA_DIR="${MEDIA_DIR:-$APP_ROOT/media}"
BACKUP_DIR="${BACKUP_DIR:-$APP_ROOT/backups/scheduled}"
LOG_FILE="${LOG_FILE:-$BACKUP_DIR/backup.log}"
KEEP_DAILY="${KEEP_DAILY:-14}"
KEEP_WEEKLY="${KEEP_WEEKLY:-8}"
WEEKLY_DAY="${WEEKLY_DAY:-7}"
OFFSITE_HOOK="${OFFSITE_HOOK:-}"

if [ -z "${PYTHON:-}" ]; then
  if [ -n "${VENV:-}" ] && [ -x "$VENV/bin/python" ]; then PYTHON="$VENV/bin/python"
  else
    name="$(basename "$APP_ROOT")"
    cand="$(ls -d "$HOME"/virtualenv/"$name"/*/ 2>/dev/null | sort -V | tail -n1 || true)"
    if [ -n "$cand" ] && [ -x "${cand%/}/bin/python" ]; then PYTHON="${cand%/}/bin/python"; else PYTHON="$(command -v python3 || true)"; fi
  fi
fi

mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly"
chmod 700 "$BACKUP_DIR" "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly" 2>/dev/null || true
log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE"; printf '%s\n' "$*"; }
fail() { log "ERROR: $*"; exit 1; }

LOCK="$BACKUP_DIR/.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  # a lock older than 3 hours is a crashed run
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then rmdir "$LOCK" 2>/dev/null; mkdir "$LOCK" 2>/dev/null || exit 2
  else log "ERROR: another backup is running ($LOCK)"; exit 2; fi
fi
TMP="$BACKUP_DIR/.tmp.$$"
cleanup() { rm -rf "$TMP"; rmdir "$LOCK" 2>/dev/null || true; }
trap cleanup EXIT
mkdir -p "$TMP"

[ -n "$PYTHON" ] && [ -x "$PYTHON" ] || fail "no python found (set PYTHON=/path/to/python)"
[ -f "$DB_PATH" ] || fail "database not found: $DB_PATH"

stamp="$(date '+%Y%m%d-%H%M%S')"
log "backup start ($stamp) db=$DB_PATH"

# 1. Consistent online copy (SQLite backup API; safe while the site is in use), then verify the COPY.
"$PYTHON" - "$DB_PATH" "$TMP/db.sqlite3" <<'PYEOF' || fail "database copy or integrity check failed"
import sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=60)
dst = sqlite3.connect(dst_path)
src.backup(dst)
src.close()
result = dst.execute("PRAGMA integrity_check").fetchall()
dst.close()
if result != [("ok",)]:
    print("integrity_check failed:", result[:5], file=sys.stderr)
    sys.exit(1)
PYEOF

db_out="$BACKUP_DIR/daily/db-$stamp.sqlite3.gz"
gzip -c "$TMP/db.sqlite3" > "$db_out.part" && gzip -t "$db_out.part" || fail "gzip of database copy failed"
mv "$db_out.part" "$db_out"; chmod 600 "$db_out"
log "database backup ok: $db_out ($(wc -c < "$db_out" | tr -d ' ') bytes, integrity ok)"
made=("$db_out")

# 2. Media (uploaded photos, certificates)
if [ -d "$MEDIA_DIR" ]; then
  media_out="$BACKUP_DIR/daily/media-$stamp.tar.gz"
  tar -czf "$media_out.part" -C "$(dirname "$MEDIA_DIR")" "$(basename "$MEDIA_DIR")" 2>>"$LOG_FILE"
  rc=$?
  # tar exit 1 = "a file changed while reading" (a live upload): the archive is still usable.
  if [ "$rc" -gt 1 ]; then rm -f "$media_out.part"; fail "media tar failed (exit $rc)"; fi
  gzip -t "$media_out.part" || { rm -f "$media_out.part"; fail "media archive is corrupt"; }
  mv "$media_out.part" "$media_out"; chmod 600 "$media_out"
  log "media backup ok: $media_out"
  made+=("$media_out")
else
  log "media folder not found ($MEDIA_DIR): skipped"
fi

# 3. Weekly copy
if [ "${FORCE_WEEKLY:-0}" = "1" ] || [ "$(date +%u)" = "$WEEKLY_DAY" ]; then
  for f in "${made[@]}"; do cp "$f" "$BACKUP_DIR/weekly/"; chmod 600 "$BACKUP_DIR/weekly/$(basename "$f")"; done
  log "weekly copy made"
fi

# 4. Retention: newest N per kind (names sort by time)
prune() {  # dir prefix keep
  local n=0 f
  while IFS= read -r f; do
    n=$((n + 1))
    if [ "$n" -gt "$3" ]; then rm -f -- "$f"; log "pruned $(basename "$f")"; fi
  done < <(ls -1 "$1"/"$2"-* 2>/dev/null | sort -r)
}
for kind in db media; do
  prune "$BACKUP_DIR/daily" "$kind" "$KEEP_DAILY"
  prune "$BACKUP_DIR/weekly" "$kind" "$KEEP_WEEKLY"
done

date -u '+%Y-%m-%dT%H:%M:%SZ' > "$BACKUP_DIR/LAST_BACKUP_OK"
log "backup finished ok"

# 5. Optional off-box copy. The server disk is a single point of failure.
if [ -n "$OFFSITE_HOOK" ]; then
  if "$OFFSITE_HOOK" "$BACKUP_DIR" >> "$LOG_FILE" 2>&1; then log "off-site hook ok"
  else log "ERROR: off-site hook failed (local backup is fine)"; exit 3; fi
else
  log "note: OFFSITE_HOOK not set, backups exist only on this server"
fi
exit 0
