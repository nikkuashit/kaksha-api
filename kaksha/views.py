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


@require_GET
def health(request):
    """Public liveness + version check. Reveals nothing but a commit id.

    Used by the GitHub deploy workflow to confirm the new version is live.
    """
    return JsonResponse({'status': 'ok', 'commit': _deployed_commit()})
