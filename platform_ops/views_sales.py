"""Company console > Sales: leads, the pipeline, trials and where new schools get stuck."""
import logging
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.conf import settings
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.audit import record_audit

from .capabilities import platform_role
from .models import Lead, LeadActivity
from .permissions import HasCapability

logger = logging.getLogger(__name__)
User = get_user_model()
STUCK_AFTER_DAYS = 7
EXTEND_MAX_DAYS = 30
TEXT = 200


class Page(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


def _lead_row(lead, today=None):
    today = today or timezone.localdate()
    return {
        'id': lead.pk, 'school_name': lead.school_name, 'contact_name': lead.contact_name, 'phone': lead.phone,
        'email': lead.email, 'city': lead.city, 'students_estimate': lead.students_estimate, 'source': lead.source,
        'status': lead.status, 'owner': lead.owner.get_username() if lead.owner_id else None,
        'follow_up_on': lead.follow_up_on, 'follow_up_due': bool(lead.follow_up_on and lead.follow_up_on <= today and lead.status in Lead.OPEN),
        'lost_reason': lead.lost_reason, 'school_id': str(lead.organization_id) if lead.organization_id else None,
        'created_at': lead.created_at, 'last_contacted_at': lead.last_contacted_at,
        'alert': getattr(lead, 'alert', None),
    }


def _activity(a):
    return {'id': a.pk, 'kind': a.kind, 'author': a.author_name, 'body': a.body, 'created_at': a.created_at}


def _detail(lead):
    return {**_lead_row(lead), 'activities': [_activity(a) for a in lead.activities.all()]}


ALERT_SENT, ALERT_FAILED, ALERT_OFF = 'Alert email sent', 'Alert email FAILED', 'No alert email'


def _alert_team(lead, note=''):
    """Email the team about a new website lead, and RECORD what happened on the lead so a missing alert is visible
    in the console (an alert that fails must never be silent)."""
    to = getattr(settings, 'LEAD_NOTIFY_EMAIL', '')
    if not to:
        logger.warning('Lead %s saved but LEAD_NOTIFY_EMAIL is not set, so nobody was emailed.', lead.pk)
        _log(lead, 'email', f'{ALERT_OFF}: LEAD_NOTIFY_EMAIL is not set on the server.')
        return False
    try:
        send_mail(f'New Kaksha lead: {lead.school_name}',
                  f'{lead.school_name}\n{lead.contact_name}\n{lead.phone}\n{lead.city}\n\n{note}',
                  getattr(settings, 'DEFAULT_FROM_EMAIL', None), [to], fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - the visitor still gets "thanks"; the lead is already stored
        logger.exception('Lead %s saved but the alert email to %s failed', lead.pk, to)
        _log(lead, 'email', f'{ALERT_FAILED}: {type(exc).__name__}. Run "python manage.py send_test_email" on the server.')
        return False
    _log(lead, 'email', f'{ALERT_SENT} to {to}.')
    return True


def _log(lead, kind, body, user=None):
    name = (user.get_full_name() or user.get_username()) if user else 'Website'
    return LeadActivity.objects.create(lead=lead, kind=kind, body=body, author=user, author_name=name)


def _clean_lead(data, partial=False):
    """-> (values, errors) from a request body for the editable fields."""
    values, errors = {}, {}
    text = lambda key, n=TEXT: str(data.get(key) or '').strip()[:n]   # noqa: E731
    if not partial or 'school_name' in data:
        values['school_name'] = text('school_name')
        if not values['school_name']:
            errors['school_name'] = ['Enter the school name.']
    for key in ('contact_name', 'city'):
        if key in data:
            values[key] = text(key)
    if 'phone' in data:
        from tenants.signup_verification import display_phone, normalise_target, CodeError
        raw = text('phone', 30)
        try:
            values['phone'] = display_phone(normalise_target('phone', raw)) if raw else ''
        except CodeError:
            errors['phone'] = ['Enter a valid 10-digit Indian mobile number.']
    if 'email' in data:
        raw = text('email', 254).lower()
        try:
            if raw:
                validate_email(raw)
            values['email'] = raw
        except DjangoValidationError:
            errors['email'] = ['Enter a valid email address.']
    if 'students_estimate' in data:
        raw = data.get('students_estimate')
        if raw in (None, ''):
            values['students_estimate'] = None
        elif str(raw).isdigit() and 0 < int(raw) <= 200000:
            values['students_estimate'] = int(raw)
        else:
            errors['students_estimate'] = ['Enter the number of students.']
    if 'source' in data:
        if data['source'] not in dict(Lead.SOURCE_CHOICES):
            errors['source'] = ['Choose website, referral, event, phone call or other.']
        else:
            values['source'] = data['source']
    if 'follow_up_on' in data:
        raw = data['follow_up_on']
        try:
            values['follow_up_on'] = date.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            errors['follow_up_on'] = ['Use a date like 2026-12-31.']
    return values, errors


# ------------------------------------------------------------------ public form


class PublicLeadView(APIView):
    """POST /platform/public/leads/ : the landing page's "request a call" form. No login. Limited per caller; a hidden
    field catches robots; the same phone number twice in a day is answered but not stored again."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'lead_form'

    def post(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        # A plain HTML form post (the landing page has no JavaScript) is answered with a redirect back to the page,
        # where a CSS-only message shows; an API client posting JSON gets JSON.
        is_form = (request.content_type or '').startswith(('application/x-www-form-urlencoded', 'multipart/form-data'))
        back = self._back(data)
        thanks = self._redirect('#call-thanks', back) if is_form else Response({'received': True})
        if str(data.get('website') or '').strip():            # the honeypot: people leave it empty
            return thanks
        values, errors = _clean_lead({**dict(data.items()), 'source': 'website'})
        if not values.get('phone'):
            errors.setdefault('phone', ['Please give a mobile number so we can call you.'])
        if errors:
            return self._redirect('#call-error', back) if is_form else Response(errors, status=status.HTTP_400_BAD_REQUEST)
        if Lead.objects.filter(phone=values['phone'], created_at__gte=timezone.now() - timedelta(days=1)).exists():
            return thanks
        lead = Lead.objects.create(**values)
        note = str(data.get('message') or '').strip()[:1000]
        _log(lead, 'web', note or 'Asked for a call from the website.')
        _alert_team(lead, note)
        return thanks

    def handle_exception(self, exc):
        # A plain form post must never end on a page of raw JSON (rate limit, bad body): send the visitor back
        # to the page, where the CSS-only message tells them to try again or phone us.
        from rest_framework.exceptions import Throttled, ParseError, UnsupportedMediaType
        request = getattr(self, 'request', None)
        content_type = (getattr(request, 'content_type', '') or '') if request is not None else ''
        if isinstance(exc, (Throttled, ParseError, UnsupportedMediaType)) and content_type.startswith(
                ('application/x-www-form-urlencoded', 'multipart/form-data')):
            return self._redirect('#call-error', self._back(getattr(request, 'data', None)))
        return super().handle_exception(exc)

    # Pages the form may send the visitor back to (the English page and its translations). Anything else means '/':
    # the value comes from a public form, so it must never be a free-form redirect target.
    RETURN_PATHS = ('/', '/hi/')

    @classmethod
    def _back(cls, data):
        try:
            value = str(data.get('return') or '/').strip()
        except AttributeError:
            return '/'
        return value if value in cls.RETURN_PATHS else '/'

    @staticmethod
    def _redirect(anchor, back='/'):
        from django.http import HttpResponseRedirect
        base = (getattr(settings, 'FRONTEND_URL', '') or '').split(',')[0].strip().rstrip('/') or ''
        return HttpResponseRedirect(f'{base}{back}{anchor}', status=303)


# ------------------------------------------------------------------ the team's leads


class LeadListView(APIView):
    """GET ?status=open|new|...&owner=me|none|<username>&due=1&q=&page=   POST creates a lead by hand."""
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('leads.write' if self.request.method == 'POST' else 'leads.read')()]

    def get(self, request):
        q = request.query_params
        qs = Lead.objects.select_related('owner').annotate(
            alert_sent=Exists(LeadActivity.objects.filter(lead=OuterRef('pk'), kind='email', body__startswith=ALERT_SENT)),
            alert_failed=Exists(LeadActivity.objects.filter(lead=OuterRef('pk'), kind='email', body__startswith=ALERT_FAILED)),
            alert_off=Exists(LeadActivity.objects.filter(lead=OuterRef('pk'), kind='email', body__startswith=ALERT_OFF)))
        st = q.get('status')
        if st == 'open':
            qs = qs.filter(status__in=Lead.OPEN)
        elif st in dict(Lead.STATUS_CHOICES):
            qs = qs.filter(status=st)
        if q.get('owner') == 'me':
            qs = qs.filter(owner=request.user)
        elif q.get('owner') == 'none':
            qs = qs.filter(owner__isnull=True)
        elif q.get('owner'):
            qs = qs.filter(owner__username=q['owner'])
        if q.get('due'):
            qs = qs.filter(status__in=Lead.OPEN, follow_up_on__lte=timezone.localdate())
        if q.get('q'):
            t = q['q'].strip()
            qs = qs.filter(Q(school_name__icontains=t) | Q(contact_name__icontains=t) | Q(city__icontains=t) | Q(phone__icontains=t))
        page = Page()
        rows = page.paginate_queryset(qs.order_by('-created_at'), request, view=self)
        today = timezone.localdate()
        for l in rows:
            # 'sent' | 'failed' | 'off' for website leads (what happened to the team alert); None for the rest.
            l.alert = (None if l.source != 'website' else 'sent' if l.alert_sent else 'failed' if l.alert_failed
                       else 'off' if l.alert_off else None)
        return page.get_paginated_response([_lead_row(l, today) for l in rows])

    def post(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        values, errors = _clean_lead(data)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        values.setdefault('source', 'call')
        lead = Lead.objects.create(owner=request.user, **values)
        _log(lead, 'note', str(data.get('notes') or 'Added by hand.')[:1000], request.user)
        record_audit(request, None, 'create', ('platform_ops.Lead', str(lead.pk), lead.school_name))
        return Response(_detail(lead), status=status.HTTP_201_CREATED)


class LeadDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('leads.write' if self.request.method == 'PATCH' else 'leads.read')()]

    def get(self, request, pk):
        lead = Lead.objects.select_related('owner').filter(pk=pk).first()
        return Response(_detail(lead)) if lead else Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)

    def patch(self, request, pk):
        lead = Lead.objects.select_related('owner').filter(pk=pk).first()
        if lead is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        values, errors = _clean_lead(data, partial=True)
        new_status = data.get('status')
        if new_status is not None and new_status not in dict(Lead.STATUS_CHOICES):
            errors['status'] = ['Choose new, contacted, demo booked, on trial, won or lost.']
        if new_status == 'lost' and not str(data.get('lost_reason') or lead.lost_reason).strip():
            errors['lost_reason'] = ['Say why this lead was lost.']
        if 'owner' in data:
            if data['owner'] in (None, ''):
                values['owner'] = None
            else:
                person = User.objects.filter(username=data['owner'], is_active=True).first()
                if person is None or platform_role(person) is None:
                    errors['owner'] = ['Choose a member of the Kaksha team.']
                else:
                    values['owner'] = person
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        old = lead.status
        for key, value in values.items():
            setattr(lead, key, value)
        if new_status:
            lead.status = new_status
            if 'lost_reason' in data:
                lead.lost_reason = str(data['lost_reason']).strip()[:300]
        lead.save()
        if new_status and new_status != old:
            _log(lead, 'status', f'{old} → {new_status}' + (f': {lead.lost_reason}' if new_status == 'lost' else ''), request.user)
        return Response(_detail(lead))


class LeadActivityView(APIView):
    """POST {kind: note|call|email, body}: record what happened. A call or email counts as a contact."""
    permission_classes = [IsAuthenticated, HasCapability('leads.write')]

    def post(self, request, pk):
        lead = Lead.objects.filter(pk=pk).first()
        if lead is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        kind = data.get('kind') if data.get('kind') in ('note', 'call', 'email') else 'note'
        body = str(data.get('body') or '').strip()
        if not body or len(body) > 3000:
            return Response({'body': ['Write what happened (up to 3000 characters).']}, status=status.HTTP_400_BAD_REQUEST)
        _log(lead, kind, body, request.user)
        if kind in ('call', 'email'):
            update = {'last_contacted_at': timezone.now()}
            if lead.status == 'new':
                update['status'] = 'contacted'
            Lead.objects.filter(pk=lead.pk).update(**update)
        lead.refresh_from_db()
        return Response(_detail(lead), status=status.HTTP_201_CREATED)


class LeadConvertView(APIView):
    """POST {school_id}: this lead became that school. Marks it won and links the two."""
    permission_classes = [IsAuthenticated, HasCapability('leads.write')]

    def post(self, request, pk):
        from tenants.models import Organization
        lead = Lead.objects.filter(pk=pk).first()
        org = Organization.objects.filter(pk=str((request.data or {}).get('school_id') or '')).first() \
            if str((request.data or {}).get('school_id') or '').count('-') == 4 else None
        if lead is None or org is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        lead.organization, lead.status = org, 'won'
        lead.save()
        _log(lead, 'status', f'won → linked to {org.name}', request.user)
        return Response(_detail(lead))


# ------------------------------------------------------------------ funnel and trials


def onboarding_steps():
    """How many schools reached each step of getting started, from sign-up to a first paid fee and parents invited."""
    from academics.models import Attendance, Student
    from accounts.models import UserProfile
    from fees.models import FeePayment
    from tenants.models import Organization
    signed = Organization.objects.count()
    steps = [
        ('signed_up', signed),
        ('students', Student.all_objects.filter(deleted_at__isnull=True).values('organization').distinct().count()),
        ('attendance', Attendance.objects.values('student__organization').distinct().count()),
        ('first_fee', FeePayment.objects.values('student_fee__student__organization').distinct().count()),
        ('parents', UserProfile.objects.filter(role='parent').values('organization').distinct().count()),
    ]
    return [{'step': k, 'schools': n, 'percent': round(100 * n / signed) if signed else 0} for k, n in steps]


def stuck_schools(limit=20):
    """Schools older than a week that have not added a single student: the ones sales should phone."""
    from academics.models import Student
    from tenants.models import Organization
    cutoff = timezone.now() - timedelta(days=STUCK_AFTER_DAYS)
    with_students = set(Student.all_objects.filter(deleted_at__isnull=True).values_list('organization', flat=True))
    rows = Organization.objects.filter(created_at__lt=cutoff, is_active=True).order_by('created_at')
    out = []
    for o in rows:
        if o.id not in with_students:
            out.append({'id': str(o.id), 'name': o.name, 'city': o.city, 'days': (timezone.now() - o.created_at).days})
        if len(out) >= limit:
            break
    return out


class FunnelView(APIView):
    """GET /platform/funnel/ : leads by status, how many were won, and the onboarding steps of real schools."""
    permission_classes = [IsAuthenticated, HasCapability('funnel.read')]

    def get(self, request):
        counts = {s: 0 for s, _ in Lead.STATUS_CHOICES}
        for row in Lead.objects.values('status').annotate(n=Count('id')):
            counts[row['status']] = row['n']
        total = sum(counts.values())
        closed = counts['won'] + counts['lost']
        return Response({
            'leads': {'by_status': counts, 'total': total,
                      'win_rate_percent': round(100 * counts['won'] / closed) if closed else None,
                      'follow_ups_due': Lead.objects.filter(status__in=Lead.OPEN, follow_up_on__lte=timezone.localdate()).count()},
            'onboarding': onboarding_steps(), 'stuck': stuck_schools(),
        })


class TrialsView(APIView):
    """GET /platform/trials/ : schools on trial, soonest ending first."""
    permission_classes = [IsAuthenticated, HasCapability('demos.read')]

    def get(self, request):
        from academics.models import Student
        from tenants.models import Subscription
        today = timezone.localdate()
        subs = list(Subscription.objects.filter(status='trial').select_related('organization', 'plan').order_by('trial_end_date'))
        students = dict(Student.all_objects.filter(deleted_at__isnull=True).values_list('organization')
                        .annotate(n=Count('id')))
        return Response({'results': [{
            'id': str(s.organization_id), 'name': s.organization.name, 'city': s.organization.city, 'plan': s.plan.name,
            'trial_end': s.trial_end_date, 'days_left': (s.trial_end_date - today).days if s.trial_end_date else None,
            'students': students.get(s.organization_id, 0),
        } for s in subs]})


class TrialExtendView(APIView):
    """POST /platform/trials/<school id>/extend/ {days}: more time for a trial that is still running or just ended."""
    permission_classes = [IsAuthenticated, HasCapability('demos.write')]

    def post(self, request, pk):
        from tenants.models import Subscription
        raw = (request.data or {}).get('days')
        if not str(raw).isdigit() or not 1 <= int(raw) <= EXTEND_MAX_DAYS:
            return Response({'days': [f'Choose 1 to {EXTEND_MAX_DAYS} days.']}, status=status.HTTP_400_BAD_REQUEST)
        sub = Subscription.objects.filter(organization_id=pk).select_related('organization').first()
        if sub is None or sub.status not in ('trial', 'expired'):
            return Response({'detail': 'Only a school on trial can be given more days.'}, status=status.HTTP_400_BAD_REQUEST)
        base = max(sub.trial_end_date or timezone.localdate(), timezone.localdate())
        before = {'trial_end': str(sub.trial_end_date), 'status': sub.status}
        sub.trial_end_date, sub.status = base + timedelta(days=int(raw)), 'trial'
        sub.save(update_fields=['trial_end_date', 'status', 'updated_at'])
        record_audit(request, sub.organization, 'update', sub, before=before, after={'trial_end': str(sub.trial_end_date), 'status': 'trial'},
                     extra={'extended_days': int(raw), 'by_company_staff': True})
        return Response({'id': str(sub.organization_id), 'trial_end': sub.trial_end_date})
