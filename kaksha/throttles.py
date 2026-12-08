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
    def _identity(self, request):
        """The ACCOUNT being attacked, so the failure budget is not split across spellings of it.

        username (any case) wins; with only an email, that email is resolved to its account's username when exactly
        one account has it; an unknown email keys on the email itself."""
        data = request.data if hasattr(request.data, "get") else {}
        username = str(data.get("username") or "").strip().lower()
        if username:
            return username
        email = str(data.get("email") or "").strip().lower()
        if not email:
            return None
        from django.contrib.auth import get_user_model
        names = list(get_user_model().objects.filter(email__iexact=email).values_list("username", flat=True)[:2])
        return names[0].strip().lower() if len(names) == 1 else email

    def _keys(self, request):
        name = self._identity(request)
        if not name:
            return None, None
        digest = hashlib.sha256(name.encode()).hexdigest()
        return "login-fail:" + digest, "login-fail-start:" + digest

    def _limits(self):
        return (
            int(getattr(settings, "LOGIN_MAX_FAILURES", 5)),
            int(getattr(settings, "LOGIN_FAILURE_WINDOW_SECONDS", 900)),
        )

    def allow_request(self, request, view):
        self._wait = None
        key, start_key = self._keys(request)
        if key is None:
            return True
        limit, window = self._limits()
        started = cache.get(start_key)  # when the current failure window began; gone once it has expired
        if started is not None and (cache.get(key) or 0) >= limit:
            self._wait = max(1, int(started + window - time.time()))
            return False
        return True

    def wait(self):
        return self._wait

    def record_failure(self, request):
        key, start_key = self._keys(request)
        if key is None:
            return
        _, window = self._limits()
        # cache.add is the atomic gate that opens a window; inside it cache.incr counts without a read-modify-write
        if cache.add(start_key, time.time(), timeout=window):
            cache.set(key, 1, timeout=window)
            return
        try:
            cache.incr(key)
        except ValueError:  # the counter expired between the two calls
            cache.set(key, 1, timeout=window)

    def reset(self, request):
        key, start_key = self._keys(request)
        if key is not None:
            cache.delete_many([key, start_key])
