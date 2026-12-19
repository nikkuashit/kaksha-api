"""Company console > Customers: the school directory and one school's page, and the two things support may DO
(help a school admin sign in again; switch an add-on on or off).

Business facts only: counts, plan, sign-in times. Never a student's, parent's, health or marks data. Every change is
written to the audit log of THAT school as well, so the school can see that Kaksha support touched its account."""
from django.db.models import Count, Max, Q
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from tenants.audit import record_audit
from tenants.features import FEATURE_KEYS, apply_feature_overrides, effective_features
from tenants.models import Organization, Subscription

from .capabilities import can
from .permissions import HasCapability
from .views import temporary_password


class Page(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


def _counts_by_org():
    from academics.models import Student
    students = dict(Student.all_objects.filter(deleted_at__isnull=True).values_list('organization')
                    .annotate(n=Count('id')))
    logins = dict(UserProfile.objects.filter(role='school_admin').values_list('organization')
                  .annotate(last=Max('user__last_login')))
    return students, logins


def _subscription_json(sub):
    if sub is None:
        return None
    return {'plan': sub.plan.name, 'status': sub.status, 'trial_end': sub.trial_end_date, 'start': sub.start_date,
            'end': sub.end_date, 'custom_price': str(sub.custom_price_per_student) if sub.custom_price_per_student is not None else None}


class SchoolListView(APIView):
    """GET /platform/schools/?q=&state=&page= """
    permission_classes = [IsAuthenticated, HasCapability('schools.read_basic')]

    def get(self, request):
        qs = Organization.objects.select_related('subscription__plan')
        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(email__icontains=q) | Q(city__icontains=q))
        state = request.query_params.get('state')
        if state == 'none':
            qs = qs.filter(subscription__isnull=True)
        elif state:
            qs = qs.filter(subscription__status=state)
        page = Page()
        rows = page.paginate_queryset(qs.order_by('name'), request, view=self)
        students, logins = _counts_by_org()
        data = [{
            'id': str(o.id), 'name': o.name, 'slug': o.slug, 'city': o.city, 'state': o.state, 'email': o.email,
            'is_active': o.is_active, 'created_at': o.created_at,
            'subscription': _subscription_json(getattr(o, 'subscription', None)),
            'students': students.get(o.id, 0), 'last_admin_login': logins.get(o.id),
        } for o in rows]
        return page.get_paginated_response(data)


def _org(pk):
    return Organization.objects.select_related('subscription__plan').filter(pk=pk).first()


def _not_found():
    return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)


class SchoolDetailView(APIView):
    """GET /platform/schools/<id>/ : everything support needs to understand a school, without any student data."""
    permission_classes = [IsAuthenticated, HasCapability('schools.read_basic')]

    def get(self, request, pk):
        org = _org(pk)
        if org is None:
            return _not_found()
        from academics.models import Student
        sub = getattr(org, 'subscription', None)
        admins = UserProfile.objects.filter(organization=org, role='school_admin').select_related('user')
        out = {
            'id': str(org.id), 'name': org.name, 'slug': org.slug, 'email': org.email, 'phone': org.phone, 'city': org.city,
            'state': org.state, 'is_active': org.is_active, 'created_at': org.created_at,
            'group': org.group.name if org.group_id else '',
            'subscription': _subscription_json(sub),
            'counts': {'students': Student.all_objects.filter(organization=org, deleted_at__isnull=True).count(),
                       'staff': UserProfile.objects.filter(organization=org, role='school_staff').count(),
                       'admins': admins.count()},
            'admins': [{'user_id': a.user_id, 'name': a.user.get_full_name() or a.user.get_username(),
                        'username': a.user.get_username(), 'email': a.user.email, 'is_active': a.user.is_active,
                        'last_login': a.user.last_login, 'must_change_password': a.must_change_password}
                       for a in admins],
        }
        if can(request.user, 'schools.health'):
            from notifications.models_hub import HubSettings
            hub = HubSettings.all_objects.filter(organization=org).first()
            out['health'] = {
                'hub_enabled': bool(hub and hub.enabled),
                'admins_never_signed_in': sum(1 for a in admins if a.user.last_login is None),
                'last_admin_login': max((a.user.last_login for a in admins if a.user.last_login), default=None),
            }
            out['features'] = effective_features(org, sub) if sub else {k: True for k in FEATURE_KEYS}
            out['feature_overrides'] = (sub.feature_overrides if sub else {}) or {}
        return Response(out)


class SchoolFeaturesView(APIView):
    """PATCH /platform/schools/<id>/features/ {features: {key: true|false|null}} (null = follow the plan again)."""
    permission_classes = [IsAuthenticated, HasCapability('features.write')]

    def patch(self, request, pk):
        org = _org(pk)
        if org is None:
            return _not_found()
        sub = getattr(org, 'subscription', None)
        if sub is None:
            return Response({'detail': 'This school has no plan yet.'}, status=status.HTTP_400_BAD_REQUEST)
        incoming = (request.data or {}).get('features')
        problem = apply_feature_overrides(sub, incoming)
        if problem:
            return Response({'features': [problem]}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(request, org, 'update', sub, extra={'changed_features': sorted(incoming), 'by_company_staff': True})
        return Response({'features': effective_features(org, sub), 'feature_overrides': sub.feature_overrides or {}})


class SchoolAdminPasswordView(APIView):
    """POST /platform/schools/<id>/reset-admin-password/ {user_id}: a new temporary password for a school's admin who
    cannot sign in. Shown once. The admin must change it at the next sign-in."""
    permission_classes = [IsAuthenticated, HasCapability('users.reset_password')]

    def post(self, request, pk):
        org = _org(pk)
        if org is None:
            return _not_found()
        profile = UserProfile.objects.filter(organization=org, role='school_admin',
                                             user_id=(request.data or {}).get('user_id')).select_related('user').first() \
            if str((request.data or {}).get('user_id') or '').isdigit() else None
        if profile is None:
            return Response({'detail': 'That person is not an administrator of this school.'}, status=status.HTTP_404_NOT_FOUND)
        password = temporary_password()
        profile.user.set_password(password)
        profile.user.is_active = True
        profile.user.save(update_fields=['password', 'is_active'])
        profile.must_change_password = True
        profile.save(update_fields=['must_change_password', 'updated_at'])
        record_audit(request, org, 'update', profile, extra={'admin_reset_for': profile.user.get_username(),
                                                              'by_company_staff': True})
        return Response({'username': profile.user.get_username(), 'temporary_password': password})
