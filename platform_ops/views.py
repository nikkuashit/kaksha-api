"""Company console API, mounted at /platform/. Every view needs a capability (see capabilities.py)."""
import secrets
import string

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import SUPER_ADMIN
from tenants.audit import record_audit

from .capabilities import ASSIGNABLE_ROLES, EVERYTHING, ROLE_LABELS, capabilities_for, platform_role
from . import readiness, settings_store
from .models import PlatformMember, TwoFactor
from .permissions import HasCapability, IsPlatformStaff

User = get_user_model()
PASSWORD_ALPHABET = string.ascii_letters + string.digits
NAME_MAX = 150


def temporary_password():
    """16 random letters and digits, shown to the owner ONCE; the person must change it at first sign-in."""
    while True:
        pw = ''.join(secrets.choice(PASSWORD_ALPHABET) for _ in range(16))
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def _actor_extra(request, **extra):
    """Platform staff have no school profile, so the audit row names them in its extra data."""
    return {'platform_user': request.user.get_username(), 'platform_role': platform_role(request.user), **extra}


def _audit(request, action, obj, **extra):
    record_audit(request, None, action, obj, extra=_actor_extra(request, **extra))


def _member_json(member):
    u = member.user
    return {
        'id': str(member.id), 'username': u.get_username(), 'email': u.email, 'first_name': u.first_name,
        'last_name': u.last_name, 'role': member.role, 'role_label': ROLE_LABELS.get(member.role, member.role),
        'is_active': member.is_active, 'must_change_password': member.must_change_password, 'is_owner': False,
        'last_login': u.last_login, 'created_at': member.created_at,
        'two_factor': bool(getattr(u, 'two_factor', None) and u.two_factor.confirmed_at),
    }


def _owner_json(u):
    return {
        'id': f'owner-{u.pk}', 'username': u.get_username(), 'email': u.email, 'first_name': u.first_name,
        'last_name': u.last_name, 'role': 'owner', 'role_label': ROLE_LABELS['owner'], 'is_active': u.is_active,
        'must_change_password': False, 'is_owner': True, 'last_login': u.last_login, 'created_at': u.date_joined,
        'two_factor': bool(getattr(u, 'two_factor', None) and u.two_factor.confirmed_at),
    }


def _owners():
    return User.objects.filter(Q(is_superuser=True) | Q(profile__role=SUPER_ADMIN)).distinct().order_by('username')


def two_factor_state(request):
    from .views_2fa import state
    return state(request)


class MeView(APIView):
    """Who am I in the company console, and what may I do."""
    permission_classes = [IsAuthenticated, IsPlatformStaff]

    def get(self, request):
        u, role = request.user, platform_role(request.user)
        member = getattr(u, 'platform_member', None)
        caps = capabilities_for(role)
        return Response({
            'username': u.get_username(), 'email': u.email, 'first_name': u.first_name, 'last_name': u.last_name,
            'role': role, 'role_label': ROLE_LABELS.get(role, role), 'capabilities': list(caps),
            'everything': EVERYTHING in caps, 'must_change_password': bool(member and member.must_change_password),
            'two_factor': two_factor_state(request),
        })


class TeamView(APIView):
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        cap = 'team.write' if self.request.method == 'POST' else 'team.read'
        return [IsAuthenticated(), HasCapability(cap)()]

    def get(self, request):
        members = PlatformMember.objects.select_related('user')
        rows = [_owner_json(u) for u in _owners()] + [_member_json(m) for m in members]
        return Response({'results': rows, 'assignable_roles': [{'key': r, 'label': ROLE_LABELS[r]} for r in ASSIGNABLE_ROLES]})

    def post(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        errors = {}
        username = str(data.get('username') or '').strip()
        email = str(data.get('email') or '').strip().lower()
        first = str(data.get('first_name') or '').strip()
        last = str(data.get('last_name') or '').strip()
        role = str(data.get('role') or '')
        if not (3 <= len(username) <= NAME_MAX) or ' ' in username:
            errors['username'] = ['Use 3 or more characters, without spaces.']
        elif User.objects.filter(username__iexact=username).exists():
            errors['username'] = ['This username is already taken.']
        try:
            validate_email(email)
            if User.objects.filter(email__iexact=email).exists():
                errors['email'] = ['A user with this email already exists.']
        except DjangoValidationError:
            errors['email'] = ['Enter a valid email address.']
        if not first or len(first) > NAME_MAX:
            errors['first_name'] = ['Enter the first name.']
        if len(last) > NAME_MAX:
            errors['last_name'] = ['Too long.']
        if role not in ASSIGNABLE_ROLES:
            errors['role'] = [f'Choose one of: {", ".join(ASSIGNABLE_ROLES)}. The owner role is the super admin account.']
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        password = temporary_password()
        with transaction.atomic():
            user = User.objects.create_user(username=username, email=email, password=password, first_name=first,
                                            last_name=last)       # authority comes from the PlatformMember row only
            member = PlatformMember.objects.create(user=user, role=role, must_change_password=True,
                                                   created_by=request.user)
        _audit(request, 'create', ('platform_ops.PlatformMember', str(member.pk), username), role=role)
        return Response({**_member_json(member), 'temporary_password': password}, status=status.HTTP_201_CREATED)


class _MemberAction(APIView):
    permission_classes = [IsAuthenticated, HasCapability('team.write')]

    @staticmethod
    def member(pk):
        return PlatformMember.objects.select_related('user').filter(pk=pk).first()


class TeamDetailView(_MemberAction):
    """PATCH {role?, is_active?, first_name?, last_name?}"""

    def patch(self, request, pk):
        member = self.member(pk)
        if member is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        before = {'role': member.role, 'is_active': member.is_active}
        if 'role' in data:
            if data['role'] not in ASSIGNABLE_ROLES:
                return Response({'role': [f'Choose one of: {", ".join(ASSIGNABLE_ROLES)}.']}, status=400)
            member.role = data['role']
        user = member.user
        if 'first_name' in data and str(data['first_name']).strip():
            user.first_name = str(data['first_name']).strip()[:NAME_MAX]
        if 'last_name' in data:
            user.last_name = str(data['last_name']).strip()[:NAME_MAX]
        if 'is_active' in data:
            member.is_active = bool(data['is_active'])
            user.is_active = member.is_active            # a deactivated person cannot sign in at all
        with transaction.atomic():
            member.save()
            user.save()
        _audit(request, 'update', ('platform_ops.PlatformMember', str(member.pk), user.get_username()),
               before=before, after={'role': member.role, 'is_active': member.is_active})
        return Response(_member_json(member))


class TeamResetPasswordView(_MemberAction):
    """POST: a new temporary password (shown once); the person must change it at the next sign-in."""

    def post(self, request, pk):
        member = self.member(pk)
        if member is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        password = temporary_password()
        member.user.set_password(password)
        member.user.save(update_fields=['password'])
        member.must_change_password = True
        member.save(update_fields=['must_change_password', 'updated_at'])
        _audit(request, 'update', ('platform_ops.PlatformMember', str(member.pk), member.user.get_username()),
               action_detail='password_reset')
        return Response({**_member_json(member), 'temporary_password': password})


class SettingsView(APIView):
    """GET the platform switches; PATCH {signup_verification: bool, confirm_sms_text: bool}. Owner only."""
    permission_classes = [IsAuthenticated, HasCapability('settings.manage')]

    @staticmethod
    def _payload():
        from tenants.signup_verification import verification_required
        stored = settings_store.get(settings_store.SIGNUP_VERIFICATION) or {}
        checks = readiness.signup_readiness()
        return {'signup_verification': {
            'enabled': verification_required(), 'source': 'switch' if 'enabled' in stored else 'environment',
            'sms_text_confirmed': bool(stored.get('sms_text_confirmed')), 'checks': checks,
            'can_enable': all(c['ok'] for c in checks),
            'sms_text': '{code} is your Kaksha verification code. It is valid for 10 minutes. Do not share it with anyone.',
            'updated_by': stored.get('by', ''),
        }}

    def get(self, request):
        return Response(self._payload())

    def patch(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        if 'signup_verification' not in data:
            return Response({'detail': 'Nothing to change.'}, status=status.HTTP_400_BAD_REQUEST)
        want = bool(data['signup_verification'])
        stored = settings_store.get(settings_store.SIGNUP_VERIFICATION) or {}
        confirmed = bool(data.get('confirm_sms_text')) or bool(stored.get('sms_text_confirmed'))
        if want:
            failed = [c for c in readiness.signup_readiness() if not c['ok']]
            if failed:
                return Response({'detail': 'Sign-up verification cannot be switched on yet.', 'failed': failed},
                                status=status.HTTP_400_BAD_REQUEST)
            if not confirmed:
                return Response({'detail': 'Confirm that the SMS text is approved on the DLT portal first.',
                                 'failed': [{'key': 'dlt', 'label': 'SMS text approved on DLT', 'ok': False,
                                             'detail': 'Tick the confirmation.'}]}, status=status.HTTP_400_BAD_REQUEST)
        settings_store.put(settings_store.SIGNUP_VERIFICATION,
                           {'enabled': want, 'sms_text_confirmed': confirmed, 'by': request.user.get_username()},
                           user=request.user.get_username())
        _audit(request, 'update', ('platform_ops.PlatformSetting', settings_store.SIGNUP_VERIFICATION, 'signup verification'),
               enabled=want)
        return Response(self._payload())


class TeamResetTwoFactorView(_MemberAction):
    """POST: forget someone's authenticator (a lost phone). They set it up again at their next sign-in, and every
    session they had stops working at once."""

    def post(self, request, pk):
        member = self.member(pk)
        if member is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        deleted, _ = TwoFactor.objects.filter(user=member.user).delete()
        _audit(request, 'update', ('platform_ops.PlatformMember', str(member.pk), member.user.get_username()),
               action_detail='2fa_reset', had_two_factor=bool(deleted))
        return Response({**_member_json(member), 'two_factor_reset': bool(deleted)})


class AuditPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class AuditView(APIView):
    """GET /platform/audit/?person=&action=&search=&date_from=&date_to= : every platform-level action, newest first.
    Owner only. A row appears here when it carries ``platform_user`` (the owner or a company team member did it)."""
    permission_classes = [IsAuthenticated, HasCapability('audit.read')]

    def get(self, request):
        from tenants.models import AuditLog
        qs = AuditLog.objects.filter(changes__extra__has_key='platform_user').select_related('organization')
        q = request.query_params
        if q.get('person'):
            qs = qs.filter(changes__extra__platform_user=q['person'])
        if q.get('action'):
            qs = qs.filter(action=q['action'])
        if q.get('search'):
            qs = qs.filter(Q(object_repr__icontains=q['search']) | Q(model_name__icontains=q['search']))
        if q.get('date_from'):
            qs = qs.filter(created_at__date__gte=q['date_from'])
        if q.get('date_to'):
            qs = qs.filter(created_at__date__lte=q['date_to'])
        page = AuditPagination()
        rows = page.paginate_queryset(qs.order_by('-created_at'), request, view=self)
        data = []
        for r in rows:
            extra = (r.changes or {}).get('extra') or {}
            data.append({
                'id': str(r.id), 'created_at': r.created_at, 'person': extra.get('platform_user', ''),
                'role': extra.get('platform_role', ''), 'action': r.action, 'detail': extra.get('action_detail', ''),
                'object_type': r.model_name, 'object_repr': r.object_repr,
                'school': r.organization.name if r.organization_id else '', 'ip_address': r.ip_address,
                'before': (r.changes or {}).get('before') or {}, 'after': (r.changes or {}).get('after') or {},
            })
        return page.get_paginated_response(data)


class TestEmailView(APIView):
    """POST /platform/settings/test-email/ {to?}: run the email checks and send a real test message to the owner
    (or to `to`). Owner only, a few times an hour. Shows each stage; never the password."""
    permission_classes = [IsAuthenticated, HasCapability('settings.manage')]
    throttle_scope = 'email_test'

    def post(self, request):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.core.validators import validate_email
        from . import email_check
        data = request.data if hasattr(request.data, 'get') else {}
        to = str(data.get('to') or request.user.email or '').strip()
        try:
            validate_email(to)
        except DjangoValidationError:
            return Response({'detail': 'Give a valid email address to send the test to.'}, status=status.HTTP_400_BAD_REQUEST)
        result = email_check.run_checks(to)
        _audit(request, 'update', ('platform_ops.PlatformSetting', 'email-test', 'email test'), to=to, ok=result['ok'],
               failed_stage=next((s['stage'] for s in result['stages'] if not s['ok']), ''))
        return Response({**result, 'to': to})
