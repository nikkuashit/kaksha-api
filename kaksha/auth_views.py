"""dj-rest-auth views with explicit throttle scopes (rates in REST_FRAMEWORK
DEFAULT_THROTTLE_RATES) and a per-username login lockout."""
from dj_rest_auth.views import (
    LoginView as BaseLoginView,
    PasswordChangeView as BasePasswordChangeView,
    PasswordResetConfirmView as BasePasswordResetConfirmView,
    PasswordResetView as BasePasswordResetView,
)
from rest_framework.exceptions import ValidationError

from .throttles import LoginUsernameThrottle


class LoginView(BaseLoginView):
    """POST /auth/login/: 10/min per IP (scope auth_login) plus lock-out of one
    username after LOGIN_MAX_FAILURES failures per LOGIN_FAILURE_WINDOW_SECONDS."""

    throttle_scope = "auth_login"

    def get_throttles(self):
        return super().get_throttles() + [LoginUsernameThrottle()]

    def post(self, request, *args, **kwargs):
        tracker = LoginUsernameThrottle()
        try:
            response = super().post(request, *args, **kwargs)
        except ValidationError:
            tracker.record_failure(request)
            raise
        tracker.reset(request)
        return response


class PasswordResetView(BasePasswordResetView):
    throttle_scope = "auth_password"


class PasswordResetConfirmView(BasePasswordResetConfirmView):
    throttle_scope = "auth_password"


class PasswordChangeView(BasePasswordChangeView):
    throttle_scope = "auth_password"
