"""Small project-level views."""
from pathlib import Path

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_GET


def _deployed_commit():
    """The git commit the running code was deployed from, or None.

    deploy (see .cpanel.yml) writes it to DEPLOYED_COMMIT next to manage.py.
    """
    try:
        value = (Path(settings.BASE_DIR) / 'DEPLOYED_COMMIT').read_text().strip()
    except OSError:
        return None
    return value[:40] or None


BACKUP_STALE_HOURS = 36


def _backup_marker_path():
    from decouple import config
    default = Path(settings.BASE_DIR) / 'backups' / 'scheduled' / 'LAST_BACKUP_OK'
    return Path(config('BACKUP_MARKER', default=str(default)))


def _backup_status():
    """Age of the last good scheduled backup, or None if the backup job never ran.

    Only an age in hours and ok/stale are exposed (no paths, no sizes).
    deploy/backup.sh touches the marker file after every successful run.
    """
    import time
    try:
        age = max(0, time.time() - _backup_marker_path().stat().st_mtime)
    except OSError:
        return None
    hours = round(age / 3600, 1)
    return {'age_hours': hours, 'status': 'ok' if hours <= BACKUP_STALE_HOURS else 'stale'}


@require_GET
def health(request):
    """Public liveness + version check. Reveals only: ok/error, database
    reachable, last backup age (if a backup job exists) and the commit id.

    Used by the GitHub deploy workflow to confirm the new version is live.
    Answers 503 (status "error") if the database cannot be queried.
    """
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
        db_ok = True
    except Exception:
        db_ok = False

    body = {
        'status': 'ok' if db_ok else 'error',
        'database': 'ok' if db_ok else 'error',
        'commit': _deployed_commit(),
    }
    backup = _backup_status()
    if backup is not None:
        body['backup'] = backup
    return JsonResponse(body, status=200 if db_ok else 503)
