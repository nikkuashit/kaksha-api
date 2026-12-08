"""Fee heads (CRUD + per-head collection report) and the school ReceiptTemplate settings."""
import csv
from decimal import Decimal

from django.db.models import Sum, Count
from django.http import HttpResponse
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from kaksha.csv_safe import safe_cell
from accounts.permissions import IsSchoolAdminOrAccountant, IsSchoolAdminOrAccountantOrReadOnly
from tenants.mixins import TenantScopedViewSetMixin, require_organization, scope_by_organization
from tenants.permissions import IsSameTenant

from .heads import ensure_default_heads
from .models import FeePayment, FeeStructure, StudentFee
from .models_heads import FeeHead, ReceiptTemplate
from .serializers_heads import FeeHeadSerializer, ReceiptTemplateSerializer


class FeeHeadViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """Fee heads. DELETE deactivates (never removes) so history keeps its head."""
    queryset = FeeHead.objects.all()
    serializer_class = FeeHeadSerializer
    permission_classes = [IsSchoolAdminOrAccountantOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code']
    ordering = ['name']

    def get_queryset(self):
        qs = super().get_queryset()
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        kind = self.request.query_params.get('kind')
        if kind:
            qs = qs.filter(kind=kind)
        return qs

    def list(self, request, *args, **kwargs):
        org = getattr(request, 'organization', None)
        if org is not None and request.method == 'GET':
            ensure_default_heads(org)
        return super().list(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        head = self.get_object()
        head.is_active = False
        head.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['get'], permission_classes=[IsSchoolAdminOrAccountant])
    def collection_report(self, request):
        """
        Collection per fee head: ?academic_year=&from_date=&to_date=&export=csv.
        Payments are grouped by the head of the fee structure they were paid
        against; GST is the tax part of a tax-inclusive amount.
        """
        p = request.query_params
        payments = scope_by_organization(
            FeePayment.objects.all(), request, 'student_fee__student__organization')
        fees = scope_by_organization(StudentFee.objects.all(), request, 'student__organization')
        if p.get('academic_year'):
            payments = payments.filter(student_fee__academic_year_id=p['academic_year'])
            fees = fees.filter(academic_year_id=p['academic_year'])
        if p.get('from_date'):
            payments = payments.filter(payment_date__gte=p['from_date'])
        if p.get('to_date'):
            payments = payments.filter(payment_date__lte=p['to_date'])

        key = 'student_fee__fee_structure__fee_head'
        collected = {r[key]: r for r in payments.values(key).annotate(
            total=Sum('amount'), count=Count('id'))}
        billed = {r['fee_structure__fee_head']: r for r in fees.values('fee_structure__fee_head').annotate(
            total=Sum('final_amount'), paid=Sum('paid_amount'))}
        heads = {h.pk: h for h in scope_by_organization(FeeHead.all_objects.all(), request)}

        rows = []
        for head_id in set(collected) | set(billed):
            head = heads.get(head_id)
            total = (collected.get(head_id) or {}).get('total') or Decimal('0.00')
            net, tax = head.split_tax(total) if head else (total, Decimal('0.00'))
            b = billed.get(head_id) or {}
            rows.append({
                'fee_head': str(head_id) if head_id else None,
                'name': head.name if head else 'Unassigned',
                'code': head.code if head else '',
                'kind': head.kind if head else '',
                'gst_percent': head.gst_percent if head else Decimal('0.00'),
                'payments': (collected.get(head_id) or {}).get('count') or 0,
                'billed': b.get('total') or Decimal('0.00'),
                'collected': total,
                'net_collected': net,
                'gst_collected': tax,
                'outstanding': max(Decimal('0.00'), (b.get('total') or Decimal('0.00')) - (b.get('paid') or Decimal('0.00'))),
            })
        rows.sort(key=lambda r: r['name'])
        totals = {k: sum((r[k] for r in rows), Decimal('0.00'))
                  for k in ('billed', 'collected', 'net_collected', 'gst_collected', 'outstanding')}
        totals['payments'] = sum(r['payments'] for r in rows)

        if p.get('export') == 'csv':
            resp = HttpResponse(content_type='text/csv')
            resp['Content-Disposition'] = 'attachment; filename="fee_head_collection.csv"'
            w = csv.writer(resp)
            w.writerow(['Head', 'Code', 'GST %', 'Payments', 'Billed', 'Collected', 'Net', 'GST', 'Outstanding'])
            for r in rows:
                w.writerow([safe_cell(c) for c in (
                    r['name'], r['code'], r['gst_percent'], r['payments'], r['billed'],
                    r['collected'], r['net_collected'], r['gst_collected'], r['outstanding'])])
            w.writerow(['Total', '', '', totals['payments'], totals['billed'], totals['collected'],
                        totals['net_collected'], totals['gst_collected'], totals['outstanding']])
            return resp
        return Response({'results': rows, 'totals': totals})

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdminOrAccountant])
    def assign_structures(self, request):
        """Set the head on structures: {"head": uuid, "structures": [uuid...]} (same school only)."""
        org = require_organization(request)
        head = FeeHead.all_objects.filter(pk=request.data.get('head'), organization=org).first() \
            if request.data.get('head') else None
        if head is None:
            return Response({'error': 'Fee head not found'}, status=status.HTTP_404_NOT_FOUND)
        ids = request.data.get('structures') or []
        qs = FeeStructure.objects.filter(pk__in=ids, academic_year__organization=org)
        updated = qs.update(fee_head=head)
        return Response({'updated': updated})


class ReceiptTemplateView(APIView):
    """GET/PUT/PATCH the school's receipt template; GET/POST ``preview/`` returns a sample PDF."""
    permission_classes = [IsSchoolAdminOrAccountant, IsSameTenant]

    def _current(self, request):
        org = require_organization(request)
        tpl = ReceiptTemplate.all_objects.filter(organization=org).first()
        return org, tpl

    def get(self, request):
        org, tpl = self._current(request)
        if tpl is None:
            tpl = ReceiptTemplate(organization=org)
        return Response(ReceiptTemplateSerializer(tpl, context={'request': request}).data)

    def _save(self, request, partial):
        org, tpl = self._current(request)
        ser = ReceiptTemplateSerializer(tpl, data=request.data, partial=partial or tpl is None,
                                        context={'request': request})
        ser.is_valid(raise_exception=True)
        ser.save(organization=org)
        return Response(ser.data)

    def put(self, request):
        return self._save(request, False)

    def patch(self, request):
        return self._save(request, True)


class ReceiptTemplatePreviewView(APIView):
    """Sample receipt PDF. GET uses the saved template; POST previews unsaved text fields."""
    permission_classes = [IsSchoolAdminOrAccountant, IsSameTenant]

    def _pdf(self, request, tpl):
        from .pdf_generator import generate_sample_receipt_pdf
        org = require_organization(request)
        resp = HttpResponse(generate_sample_receipt_pdf(org, tpl), content_type='application/pdf')
        resp['Content-Disposition'] = 'inline; filename="sample_receipt.pdf"'
        return resp

    def get(self, request):
        org = require_organization(request)
        return self._pdf(request, ReceiptTemplate.all_objects.filter(organization=org).first())

    def post(self, request):
        org = require_organization(request)
        saved = ReceiptTemplate.all_objects.filter(organization=org).first()
        ser = ReceiptTemplateSerializer(data={k: v for k, v in request.data.items() if k != 'logo'},
                                        partial=True, context={'request': request})
        ser.is_valid(raise_exception=True)
        tpl = ReceiptTemplate(organization=org, **ser.validated_data)
        if saved is not None:
            tpl.logo = saved.logo  # unsaved preview keeps the stored logo
        return self._pdf(request, tpl)
