"""Company console > Accounts: subscriptions, invoices (GST), payments, revenue reports, usage against cost, and the
billing switch. Business money facts only; never student or parent data."""
import csv
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMessage
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from kaksha.csv_safe import safe_row
from tenants import pricing_engine
from tenants.audit import record_audit
from tenants.models import Invoice, Organization, PricingConfig, Subscription

from . import invoicing
from .permissions import HasCapability


class Page(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


def _money(v):
    return f'{Decimal(v):.2f}'


def _invoice_row(i, today=None):
    org = i.subscription.organization
    return {'id': str(i.id), 'number': i.invoice_number, 'school': org.name, 'school_id': str(org.id), 'period': i.period,
            'amount': _money(i.amount), 'tax': _money(i.tax_amount), 'total': _money(i.total_amount), 'status': i.status,
            'invoice_date': i.invoice_date, 'due_date': i.due_date, 'paid_date': i.paid_date,
            'overdue': invoicing.is_overdue(i, today), 'payment_method': i.payment_method, 'transaction_id': i.transaction_id}


def _invoice_detail(i):
    return {**_invoice_row(i), 'notes': i.notes, 'lines': i.lines or [], 'gst_rate': str(i.gst_rate),
            'gst': [{'label': l, 'amount': _money(a)} for l, a in invoicing.gst_split(i, i.subscription.organization.state)]}


def _fail(err):
    return Response({'detail': err.message}, status=err.status)


# ------------------------------------------------------------------ subscriptions


class SubscriptionsView(APIView):
    """GET /platform/subscriptions/?q=&state=&page= : each school's plan and what it would be billed this month."""
    permission_classes = [IsAuthenticated, HasCapability('subscriptions.read')]

    def get(self, request):
        q = request.query_params
        qs = Subscription.objects.select_related('organization', 'plan')
        if q.get('state'):
            qs = qs.filter(status=q['state'])
        if q.get('q'):
            qs = qs.filter(Q(organization__name__icontains=q['q']) | Q(organization__slug__icontains=q['q']))
        page = Page()
        rows = page.paginate_queryset(qs.order_by('organization__name'), request, view=self)
        quotes = pricing_engine.quote_organizations([s.organization for s in rows])
        last = {}
        for inv in Invoice.objects.filter(subscription__in=rows).order_by('invoice_date'):
            last[inv.subscription_id] = inv
        today = timezone.localdate()
        data = []
        for s in rows:
            quote = quotes[s.organization_id]
            inv = last.get(s.id)
            data.append({
                'id': str(s.id), 'school': s.organization.name, 'school_id': str(s.organization_id), 'plan': s.plan.name,
                'status': s.status, 'students': quote['student_count'], 'monthly': _money(quote['total']),
                'trial_end': s.trial_end_date, 'end': s.end_date, 'custom_price': str(s.custom_price_per_student) if s.custom_price_per_student is not None else None,
                'last_invoice': {'number': inv.invoice_number, 'status': inv.status, 'total': _money(inv.total_amount),
                                 'overdue': invoicing.is_overdue(inv, today)} if inv else None,
            })
        resp = page.get_paginated_response(data)
        resp.data['billing_enforced'] = PricingConfig.get().billing_enforced
        return resp


# ------------------------------------------------------------------ invoices


class InvoicesView(APIView):
    """GET ?status=&school=&q=&date_from=&date_to=&page=    POST {school_id, period?, due_days?, notes?} makes one."""
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('invoices.write' if self.request.method == 'POST' else 'invoices.read')()]

    def get(self, request):
        q = request.query_params
        qs = Invoice.objects.select_related('subscription__organization')
        today = timezone.localdate()
        if q.get('status') == 'overdue':
            qs = qs.filter(status__in=('pending', 'overdue'), due_date__lt=today)
        elif q.get('status') in dict(Invoice._meta.get_field('status').choices):
            qs = qs.filter(status=q['status'])
        if q.get('school'):
            qs = qs.filter(subscription__organization_id=q['school'])
        if q.get('q'):
            qs = qs.filter(Q(invoice_number__icontains=q['q']) | Q(subscription__organization__name__icontains=q['q']))
        if q.get('date_from'):
            qs = qs.filter(invoice_date__gte=q['date_from'])
        if q.get('date_to'):
            qs = qs.filter(invoice_date__lte=q['date_to'])
        page = Page()
        rows = page.paginate_queryset(qs.order_by('-invoice_date', '-invoice_number'), request, view=self)
        return page.get_paginated_response([_invoice_row(i, today) for i in rows])

    def post(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        sub = Subscription.objects.select_related('organization').filter(organization_id=str(data.get('school_id') or '')).first() \
            if str(data.get('school_id') or '').count('-') == 4 else None
        if sub is None:
            return Response({'school_id': ['Choose a school that has a plan.']}, status=status.HTTP_400_BAD_REQUEST)
        try:
            inv = invoicing.create_invoice(sub, data.get('period') or None, data.get('due_days'), data.get('notes', ''))
        except invoicing.InvoiceError as err:
            return _fail(err)
        except (TypeError, ValueError):
            return Response({'due_days': ['Enter a number of days.']}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(request, sub.organization, 'create', inv, extra={'invoice': inv.invoice_number, 'total': _money(inv.total_amount)})
        return Response(_invoice_detail(inv), status=status.HTTP_201_CREATED)


class InvoiceDetailView(APIView):
    """GET one; PATCH {action: 'paid'|'cancel', payment_method?, transaction_id?, paid_date?}."""
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return [IsAuthenticated(), HasCapability('invoices.write' if self.request.method == 'PATCH' else 'invoices.read')()]

    @staticmethod
    def _get(pk):
        return Invoice.objects.select_related('subscription__organization').filter(pk=pk).first()

    def get(self, request, pk):
        inv = self._get(pk)
        return Response(_invoice_detail(inv)) if inv else Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)

    def patch(self, request, pk):
        inv = self._get(pk)
        if inv is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        action, before = data.get('action'), {'status': inv.status}
        try:
            if action == 'paid':
                paid_date = date.fromisoformat(data['paid_date']) if data.get('paid_date') else None
                invoicing.mark_paid(inv, data.get('payment_method', ''), data.get('transaction_id', ''), paid_date)
            elif action == 'cancel':
                invoicing.cancel(inv)
            else:
                return Response({'action': ['Choose paid or cancel.']}, status=status.HTTP_400_BAD_REQUEST)
        except invoicing.InvoiceError as err:
            return _fail(err)
        except ValueError:
            return Response({'paid_date': ['Use a date like 2026-12-31.']}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(request, inv.subscription.organization, 'update', inv, before=before, after={'status': inv.status},
                     extra={'invoice': inv.invoice_number})
        return Response(_invoice_detail(inv))


class InvoicePdfView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('invoices.read')]

    def get(self, request, pk):
        inv = Invoice.objects.select_related('subscription__organization').filter(pk=pk).first()
        if inv is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        resp = HttpResponse(invoicing.invoice_pdf(inv), content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="{inv.invoice_number.replace("/", "-")}.pdf"'
        return resp


class InvoiceSendView(APIView):
    """POST: e-mail the invoice PDF to the school's administrators."""
    permission_classes = [IsAuthenticated, HasCapability('invoices.write')]

    def post(self, request, pk):
        inv = Invoice.objects.select_related('subscription__organization').filter(pk=pk).first()
        if inv is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        if inv.status == 'cancelled':
            return Response({'detail': 'A cancelled invoice is not sent.'}, status=status.HTTP_409_CONFLICT)
        org = inv.subscription.organization
        to = sorted({a.user.email for a in UserProfile.objects.filter(organization=org, role='school_admin').select_related('user')
                     if a.user.email} | ({org.email} if org.email else set()))
        if not to:
            return Response({'detail': 'This school has no email address on file.'}, status=status.HTTP_400_BAD_REQUEST)
        msg = EmailMessage(f'Invoice {inv.invoice_number} from {settings.COMPANY_NAME}',
                           f'Dear {org.name},\n\nPlease find invoice {inv.invoice_number} for {_money(inv.total_amount)} attached. '
                           f'It is due on {inv.due_date:%d %b %Y}.\n\nThank you,\n{settings.COMPANY_NAME}',
                           getattr(settings, 'DEFAULT_FROM_EMAIL', None), to)
        msg.attach(f'{inv.invoice_number.replace("/", "-")}.pdf', invoicing.invoice_pdf(inv), 'application/pdf')
        msg.send(fail_silently=False)
        record_audit(request, org, 'update', inv, extra={'invoice': inv.invoice_number, 'emailed': len(to)})
        return Response({'sent_to': len(to)})


# ------------------------------------------------------------------ reports and usage


def _fy_bounds(label):
    """'2026-27' -> (2026-04-01, 2027-03-31)."""
    try:
        start = int(label.split('-')[0])
    except (ValueError, AttributeError, IndexError):
        start = int(invoicing.financial_year(timezone.localdate()).split('-')[0])
    return date(start, 4, 1), date(start + 1, 3, 31), f'{start}-{str(start + 1)[-2:]}'


class RevenueView(APIView):
    """GET /platform/reports/revenue/?year=2026-27[&export=csv] : money received per month, plus what is still owed."""
    permission_classes = [IsAuthenticated, HasCapability('reports.finance')]

    def get(self, request):
        first, last, label = _fy_bounds(request.query_params.get('year'))
        months = {}
        paid = Invoice.objects.filter(status='paid', paid_date__gte=first, paid_date__lte=last)
        for inv in paid:
            key = inv.paid_date.strftime('%Y-%m')
            m = months.setdefault(key, {'month': key, 'invoices': 0, 'amount': Decimal(0), 'tax': Decimal(0), 'total': Decimal(0)})
            m['invoices'] += 1
            m['amount'] += inv.amount
            m['tax'] += inv.tax_amount
            m['total'] += inv.total_amount
        rows = [{**m, 'amount': _money(m['amount']), 'tax': _money(m['tax']), 'total': _money(m['total'])} for _, m in sorted(months.items())]
        today = timezone.localdate()
        owed = Invoice.objects.filter(status__in=('pending', 'overdue'))
        overdue = owed.filter(due_date__lt=today)
        totals = {'received': _money(sum((Decimal(r['total']) for r in rows), Decimal(0))),
                  'gst_collected': _money(sum((Decimal(r['tax']) for r in rows), Decimal(0))),
                  'outstanding': _money(owed.aggregate(t=Sum('total_amount'))['t'] or 0),
                  'overdue': _money(overdue.aggregate(t=Sum('total_amount'))['t'] or 0), 'overdue_count': overdue.count()}
        if request.query_params.get('export') == 'csv':
            resp = HttpResponse(content_type='text/csv; charset=utf-8')
            resp['Content-Disposition'] = f'attachment; filename="revenue-{label}.csv"'
            w = csv.writer(resp)
            w.writerow(safe_row(['Month', 'Invoices', 'Amount (excl. GST)', 'GST', 'Total']))
            for r in rows:
                w.writerow(safe_row([r['month'], r['invoices'], r['amount'], r['tax'], r['total']]))
            w.writerow(safe_row(['Total received', '', '', totals['gst_collected'], totals['received']]))
            return resp
        return Response({'year': label, 'months': rows, 'totals': totals})


class UsageCostView(APIView):
    """GET /platform/usage-cost/?period=YYYY-MM : message usage and what it cost us, per school, against what we billed."""
    permission_classes = [IsAuthenticated, HasCapability('usage.read')]

    def get(self, request):
        from notifications.models_hub import UsageLedger
        period = request.query_params.get('period') or pricing_engine.current_period()
        if not pricing_engine.valid_period(period):
            return Response({'period': ['Use a period like 2026-12.']}, status=status.HTTP_400_BAD_REQUEST)
        rows = {}
        for r in UsageLedger.all_objects.filter(period=period).select_related('organization'):
            o = rows.setdefault(r.organization_id, {'school': r.organization.name, 'school_id': str(r.organization_id),
                                                    'messages': 0, 'cost': Decimal(0), 'by_channel': {}})
            o['messages'] += r.count
            o['cost'] += r.est_cost
            ch = o['by_channel'].setdefault(r.channel, {'messages': 0, 'cost': Decimal(0)})
            ch['messages'] += r.count
            ch['cost'] += r.est_cost
        billed = dict(Invoice.objects.filter(period=period).exclude(status='cancelled')
                      .values_list('subscription__organization_id').annotate(t=Sum('amount')))
        out = []
        for oid, o in rows.items():
            b = Decimal(billed.get(oid) or 0)
            out.append({**o, 'cost': _money(o['cost']), 'billed': _money(b), 'margin': _money(b - o['cost']),
                        'by_channel': {k: {'messages': v['messages'], 'cost': _money(v['cost'])} for k, v in o['by_channel'].items()}})
        out.sort(key=lambda r: -Decimal(r['cost']))
        total_cost = sum((Decimal(r['cost']) for r in out), Decimal(0))
        return Response({'period': period, 'results': out, 'total_cost': _money(total_cost),
                         'total_billed': _money(sum((Decimal(r['billed']) for r in out), Decimal(0)))})


# ------------------------------------------------------------------ the billing switch


def _billing_state():
    cfg = PricingConfig.get()
    quotes = pricing_engine.quote_organizations(Organization.objects.filter(is_active=True))
    payable = [q['would_be_payable'] for q in quotes.values()]
    return {'enforced': cfg.billing_enforced, 'schools': len(payable), 'paying_schools': sum(1 for p in payable if p > 0),
            'monthly_total': _money(sum(payable, Decimal(0))), 'base_price': _money(cfg.base_price_per_student_month),
            'gst_rate': str(cfg.gst_rate)}


class BillingView(APIView):
    """GET the switch and a preview of what every school would be charged; PATCH {enforced, confirm}: owner only."""
    permission_classes = [IsAuthenticated, HasCapability('billing.manage')]

    def get(self, request):
        return Response(_billing_state())

    def patch(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        if 'enforced' not in data:
            return Response({'detail': 'Nothing to change.'}, status=status.HTTP_400_BAD_REQUEST)
        want = bool(data['enforced'])
        cfg = PricingConfig.get()
        if want and not cfg.billing_enforced:
            if data.get('confirm') is not True:
                return Response({'confirm': ['Confirm that you want schools to be charged.']}, status=status.HTTP_400_BAD_REQUEST)
            if _billing_state()['paying_schools'] == 0:
                return Response({'detail': 'No school would be charged anything. Set the prices first.'}, status=status.HTTP_400_BAD_REQUEST)
        before = {'billing_enforced': cfg.billing_enforced}
        cfg.billing_enforced, cfg.updated_by = want, request.user
        cfg.save()
        record_audit(request, None, 'update', cfg, before=before, after={'billing_enforced': want})
        return Response(_billing_state())
