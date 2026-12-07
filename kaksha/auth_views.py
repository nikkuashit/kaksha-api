"""dj-rest-auth views with explicit throttle scopes (rates in REST_FRAMEWORK
DEFAULT_THROTTLE_RATES) and a per-username login lockout."""
from dj_rest_auth.views import (
    LoginView as BaseLoginView,
    PasswordChangeView as BasePasswordChangeView,
    PasswordResetConfirmView as BasePasswordResetConfirmView,
    PasswordResetView as BasePasswordResetView,
)
from django.core.cache import cache
from dj_rest_auth.views import LogoutView as BaseLogoutView
from rest_framework.exceptions import Throttled, ValidationError

from tenants.audit import record_sign_in_event

from .throttles import LoginUsernameThrottle


def _attempted_username(request):
    data = request.data if hasattr(request.data, "get") else {}
    return str(data.get("username") or data.get("email") or "").strip()


class LoginView(BaseLoginView):
    """POST /auth/login/: 10/min per IP (scope auth_login) plus lock-out of one
    username after LOGIN_MAX_FAILURES failures per LOGIN_FAILURE_WINDOW_SECONDS."""

    throttle_scope = "auth_login"

    def get_throttles(self):
        return super().get_throttles() + [LoginUsernameThrottle()]

    def check_throttles(self, request):
        try:
            super().check_throttles(request)
        except Throttled:
            name = _attempted_username(request)
            # one row per username per minute, so a locked-out attacker cannot flood the log
            if name and cache.add("audit-throttle:" + name.lower(), 1, timeout=60):
                record_sign_in_event(request, "login_failed", username=name, reason="locked_out_or_rate_limited")
            raise

    def post(self, request, *args, **kwargs):
        tracker = LoginUsernameThrottle()
        try:
            response = super().post(request, *args, **kwargs)
        except ValidationError:
            tracker.record_failure(request)
            record_sign_in_event(request, "login_failed", username=_attempted_username(request),
                                 reason="invalid_credentials")
            raise
        tracker.reset(request)
        if response.status_code == 200:
            record_sign_in_event(request, "login", user=getattr(self, "user", None),
                                 username=_attempted_username(request))
        return response


class LogoutView(BaseLogoutView):
    def post(self, request, *args, **kwargs):
        user = request.user if getattr(request.user, "is_authenticated", False) else None
        if user is None:
            try:
                from django.contrib.auth import get_user_model
                from rest_framework_simplejwt.tokens import RefreshToken
                uid = RefreshToken(request.data.get("refresh"))["user_id"]
                user = get_user_model().objects.filter(pk=uid).first()
            except Exception:
                user = None
        response = super().post(request, *args, **kwargs)
        if response.status_code == 200 and user is not None:
            record_sign_in_event(request, "logout", user=user)
        return response


class PasswordResetView(BasePasswordResetView):
    throttle_scope = "auth_password"


class PasswordResetConfirmView(BasePasswordResetConfirmView):
    throttle_scope = "auth_password"


class PasswordChangeView(BasePasswordChangeView):
    throttle_scope = "auth_password"

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if response.status_code == 200:
            record_sign_in_event(request, "password_change", user=request.user)
        return response
