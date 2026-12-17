"""/platform/2fa/: set up, confirm and pass the second step. Open to any platform staff (they need it to get in)."""
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import twofactor as tf
from .models import TwoFactor
from .permissions import IsPlatformStaff
from .views import _audit


class _Base(APIView):
    permission_classes = [IsAuthenticated, IsPlatformStaff]
    throttle_scope = 'platform_2fa'

    @staticmethod
    def factor(user):
        return TwoFactor.objects.filter(user=user).first()


def state(request):
    """What the console needs to know to decide whether to ask for a code."""
    factor = TwoFactor.objects.filter(user=request.user).first()
    return {'required': tf.required(), 'enabled': bool(factor and factor.confirmed_at),
            'verified': bool(factor and tf.verified(request))}


class StatusView(_Base):
    def get(self, request):
        return Response(state(request))


class SetupView(_Base):
    """POST: a fresh secret for the authenticator app (QR code and typed key). Not active until /enable/ succeeds."""

    def post(self, request):
        factor = self.factor(request.user)
        if factor is not None and factor.confirmed_at:
            return Response({'detail': 'Two-factor sign-in is already on. Ask the owner to reset it if the phone was lost.'},
                            status=status.HTTP_409_CONFLICT)
        secret = tf.new_secret()
        TwoFactor.objects.update_or_create(user=request.user, defaults={
            'secret_encrypted': tf.encrypt(secret), 'confirmed_at': None, 'recovery_hashes': [], 'last_step': 0,
            'failed_attempts': 0, 'locked_until': None})
        url = tf.otpauth_url(secret, request.user.get_username())
        return Response({'secret': secret, 'otpauth_url': url, 'qr': tf.qr_data_url(url)})


def _bad(factor, message='That code is not right. Check the time on your phone and try again.'):
    tf.register_failure(factor)
    return Response({'detail': message}, status=status.HTTP_400_BAD_REQUEST)


def _locked():
    return Response({'detail': 'Too many wrong codes. Please wait a few minutes and try again.'},
                    status=status.HTTP_429_TOO_MANY_REQUESTS, headers={'Retry-After': str(tf.LOCK_SECONDS)})


class EnableView(_Base):
    """POST {code}: proves the app shows the right codes, switches 2FA on, returns recovery codes ONCE and a token."""

    def post(self, request):
        factor = self.factor(request.user)
        if factor is None or factor.confirmed_at:
            return Response({'detail': 'Start the setup first.'}, status=status.HTTP_400_BAD_REQUEST)
        if tf.locked(factor):
            return _locked()
        step = tf.match_step(tf.decrypt(factor.secret_encrypted), (request.data or {}).get('code'))
        if step is None:
            return _bad(factor)
        plain, hashes = tf.new_recovery_codes()
        factor.confirmed_at, factor.last_step, factor.recovery_hashes = timezone.now(), step, hashes
        factor.failed_attempts, factor.locked_until = 0, None
        factor.save()
        _audit(request, 'update', ('platform_ops.TwoFactor', str(request.user.pk), request.user.get_username()),
               action_detail='2fa_enabled')
        return Response({'token': tf.issue_token(request.user, factor), 'recovery_codes': plain})


class VerifyView(_Base):
    """POST {code} or {recovery_code}: the second step of signing in. Returns the step-up token."""

    def post(self, request):
        factor = self.factor(request.user)
        if factor is None or not factor.confirmed_at:
            return Response({'detail': 'Set up two-factor sign-in first.'}, status=status.HTTP_400_BAD_REQUEST)
        if tf.locked(factor):
            return _locked()
        data = request.data or {}
        if data.get('recovery_code'):
            if not tf.use_recovery_code(factor, data['recovery_code']):
                return _bad(factor, 'That recovery code is not valid or was already used.')
            factor.failed_attempts = 0
            factor.save(update_fields=['recovery_hashes', 'failed_attempts'])
            _audit(request, 'update', ('platform_ops.TwoFactor', str(request.user.pk), request.user.get_username()),
                   action_detail='recovery_code_used', remaining=len(factor.recovery_hashes))
            return Response({'token': tf.issue_token(request.user, factor), 'recovery_codes_left': len(factor.recovery_hashes)})
        step = tf.match_step(tf.decrypt(factor.secret_encrypted), data.get('code'), after=factor.last_step)
        if step is None:
            return _bad(factor)
        factor.last_step, factor.failed_attempts = step, 0
        factor.save(update_fields=['last_step', 'failed_attempts'])
        return Response({'token': tf.issue_token(request.user, factor)})
