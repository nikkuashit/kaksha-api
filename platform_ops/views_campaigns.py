"""Campaigns: email announcements to school administrators, with a preview, a one-time confirmed send and opt-out.

Only school administrators are written to (the person who runs the school account), once each, never an address that
opted out. Every message ends with a link to stop campaign email; account and billing mail is not affected.
"""
import logging
from html import escape

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.audit import record_audit

from .models import Campaign, CampaignOptOut
from .permissions import HasCapability

logger = logging.getLogger('kaksha.platform')
MAX_RECIPIENTS = 500
SALT = 'campaign-optout'
SAMPLE = 5


class Page(PageNumberPagination):
    page_size = 20


def mask_email(email):
    name, _, domain = email.partition('@')
    return f"{name[:1]}{'*' * max(1, len(name) - 1)}@{domain}"


def recipients(audience):
    """-> (emails to write to, number skipped because they opted out). One address once, sorted."""
    from accounts.models import UserProfile
    from tenants.models import Organization
    orgs = Organization.objects.filter(is_active=True)
    if audience == 'trial':
        orgs = orgs.filter(subscription__status='trial')
    elif audience == 'active':
        orgs = orgs.filter(subscription__status='active')
    elif audience == 'ended':
        orgs = orgs.filter(subscription__status__in=('cancelled', 'expired'))
    found = {p.user.email.strip().lower() for p in UserProfile.objects.filter(organization__in=orgs, role='school_admin',
                                                                               user__is_active=True).select_related('user')
             if p.user.email}
    out = set(CampaignOptOut.objects.filter(email__in=found).values_list('email', flat=True))
    return sorted(found - out), len(out)


def unsubscribe_url(request, email):
    return request.build_absolute_uri(f"/platform/unsubscribe/{signing.dumps(email, salt=SALT)}/")


def compose(campaign, link):
    return f'{campaign.body.strip()}\n\n--\nKaksha by Curiosity Desk\nTo stop these announcements: {link}\n'


def _row(c):
    return {'id': c.id, 'name': c.name, 'subject': c.subject, 'body': c.body, 'audience': c.audience, 'status': c.status,
            'created_at': c.created_at, 'sent_at': c.sent_at, 'sent_count': c.sent_count, 'failed_count': c.failed_count,
            'skipped_count': c.skipped_count}


def _clean(data, partial=False):
    values, errors = {}, {}
    for key, limit in (('name', 150), ('subject', 200), ('body', 10000)):
        if key in data or not partial:
            v = str(data.get(key) or '').strip()
            if not v:
                errors[key] = ['This field is required.']
            elif len(v) > limit:
                errors[key] = [f'At most {limit} characters.']
            values[key] = v
    if 'audience' in data or not partial:
        a = data.get('audience', 'all')
        if a not in dict(Campaign.AUDIENCES):
            errors['audience'] = ['Choose who should get it.']
        values['audience'] = a
    return values, errors


class CampaignsView(APIView):
    """GET /platform/campaigns/ ; POST makes a draft."""
    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('campaigns.write' if self.request.method == 'POST' else 'campaigns.read')()]

    def get(self, request):
        page = Page()
        rows = page.paginate_queryset(Campaign.objects.all(), request, view=self)
        return page.get_paginated_response([_row(c) for c in rows])

    def post(self, request):
        values, errors = _clean(request.data)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        c = Campaign.objects.create(created_by=request.user, **values)
        record_audit(request, None, 'create', c)
        return Response(_row(c), status=status.HTTP_201_CREATED)


class CampaignView(APIView):
    """GET one; PATCH edits a draft; DELETE removes a draft."""
    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('campaigns.read' if self.request.method == 'GET' else 'campaigns.write')()]

    @staticmethod
    def _get(pk):
        return Campaign.objects.filter(pk=pk).first()

    def get(self, request, pk):
        c = self._get(pk)
        return Response(_row(c)) if c else Response({'detail': 'Not found.'}, status=404)

    def patch(self, request, pk):
        c = self._get(pk)
        if not c:
            return Response({'detail': 'Not found.'}, status=404)
        if c.status != 'draft':
            return Response({'detail': 'A sent campaign cannot be changed.'}, status=status.HTTP_400_BAD_REQUEST)
        values, errors = _clean(request.data, partial=True)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        for k, v in values.items():
            setattr(c, k, v)
        c.save()
        record_audit(request, None, 'update', c)
        return Response(_row(c))

    def delete(self, request, pk):
        c = self._get(pk)
        if not c:
            return Response({'detail': 'Not found.'}, status=404)
        if c.status != 'draft':
            return Response({'detail': 'A sent campaign cannot be removed.'}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(request, None, 'delete', c)
        c.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CampaignPreviewView(APIView):
    """GET /platform/campaigns/<id>/preview/ : who would get it, and exactly how it would read."""
    permission_classes = [IsAuthenticated, HasCapability('campaigns.read')]

    def get(self, request, pk):
        c = Campaign.objects.filter(pk=pk).first()
        if not c:
            return Response({'detail': 'Not found.'}, status=404)
        emails, skipped = recipients(c.audience)
        return Response({'count': len(emails), 'skipped_opted_out': skipped, 'too_many': len(emails) > MAX_RECIPIENTS,
                         'limit': MAX_RECIPIENTS, 'sample': [mask_email(e) for e in emails[:SAMPLE]],
                         'subject': c.subject, 'text': compose(c, unsubscribe_url(request, 'someone@example.com'))})


class CampaignSendView(APIView):
    """POST /platform/campaigns/<id>/send/ {confirm: true} : sends it once. A second send is refused."""
    permission_classes = [IsAuthenticated, HasCapability('campaigns.write')]

    def post(self, request, pk):
        c = Campaign.objects.filter(pk=pk).first()
        if not c:
            return Response({'detail': 'Not found.'}, status=404)
        if c.status != 'draft':
            return Response({'detail': 'This campaign was already sent.'}, status=status.HTTP_400_BAD_REQUEST)
        if request.data.get('confirm') is not True:
            return Response({'detail': 'Confirm that you want to send this to everyone in the preview.'}, status=400)
        emails, skipped = recipients(c.audience)
        if not emails:
            return Response({'detail': 'Nobody would receive this.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(emails) > MAX_RECIPIENTS:
            return Response({'detail': f'More than {MAX_RECIPIENTS} people: narrow the audience.'}, status=400)
        # Mark it sent BEFORE sending so a double click or a retry can never send it twice.
        updated = Campaign.objects.filter(pk=c.pk, status='draft').update(status='sent', sent_at=timezone.now())
        if not updated:
            return Response({'detail': 'This campaign was already sent.'}, status=status.HTTP_400_BAD_REQUEST)
        sent = failed = 0
        for email in emails:
            try:
                send_mail(c.subject, compose(c, unsubscribe_url(request, email)), getattr(settings, 'DEFAULT_FROM_EMAIL', None),
                          [email], fail_silently=False)
                sent += 1
            except Exception:                         # one bad address must not stop the rest; never log the address
                failed += 1
                logger.warning('campaign %s: one message failed', c.pk)
        Campaign.objects.filter(pk=c.pk).update(sent_count=sent, failed_count=failed, skipped_count=skipped)
        c.refresh_from_db()
        record_audit(request, None, 'update', c, extra={'campaign': c.name, 'sent': sent, 'failed': failed})
        return Response(_row(c))


class UnsubscribeView(APIView):
    """GET shows a button (mail programs open links on their own, so GET alone never changes anything); POST opts out."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'lead_form'

    @staticmethod
    def _email(token):
        try:
            return signing.loads(token, salt=SALT)
        except signing.BadSignature:
            return None

    @staticmethod
    def _page(text, button=False):
        form = '<form method="post"><button type="submit">Stop these emails</button></form>' if button else ''
        return HttpResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                            f'<title>Kaksha</title><body style="font-family:sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem">'
                            f'<p>{escape(text)}</p>{form}</body>')

    def get(self, request, token):
        if not self._email(token):
            return self._page('This link is not valid.')
        return self._page('Stop Kaksha announcements to this address? You will still get account and billing emails.', True)

    def post(self, request, token):
        email = self._email(token)
        if not email:
            return self._page('This link is not valid.')
        CampaignOptOut.objects.get_or_create(email=email.strip().lower())
        return self._page('Done. You will not get Kaksha announcements any more.')
