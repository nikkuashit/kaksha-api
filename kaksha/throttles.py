"""Custom throttles.

LoginUsernameThrottle locks one *account* out after repeated failed logins,
however many IPs the attempts come from. The view records failures/successes
(a throttle cannot see the outcome of the request it guards).
"""
import hashlib
import time

from django.conf import settings
from django.core.cache import cache
from rest_framework.throttling import BaseThrottle


class LoginUsernameThrottle(BaseThrottle):
    def _key(self, request):
        data = request.data if hasattr(request.data, "get") else {}
        name = data.get("username") or data.get("email") or ""
        name = str(name).strip().lower()
        if not name:
            return None
        return "login-fail:" + hashlib.sha256(name.encode()).hexdigest()

    def _limits(self):
        return (
            int(getattr(settings, "LOGIN_MAX_FAILURES", 5)),
            int(getattr(settings, "LOGIN_FAILURE_WINDOW_SECONDS", 900)),
        )

    def allow_request(self, request, view):
        self._wait = None
        key = self._key(request)
        if key is None:
            return True
        limit, window = self._limits()
        entry = cache.get(key)  # (count, first_failure_timestamp)
        if entry and entry[0] >= limit:
            self._wait = max(1, int(entry[1] + window - time.time()))
            return False
        return True

    def wait(self):
        return self._wait

    def record_failure(self, request):
        key = self._key(request)
        if key is None:
            return
        _, window = self._limits()
        now = time.time()
        entry = cache.get(key)
        if not entry or entry[1] + window <= now:
            entry = (0, now)
        cache.set(key, (entry[0] + 1, entry[1]), timeout=max(1, int(entry[1] + window - now)))

    def reset(self, request):
        key = self._key(request)
        if key is not None:
            cache.delete(key)
