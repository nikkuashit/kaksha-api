"""
ID Cards App Views

Stateless PDF-generation endpoints (no CRUD model backing an "ID card" -
cards are generated on the fly from Student data). Restricted to staff/admin
since cards carry student PII/photos.
"""
import uuid

from django.http import HttpResponse

from kaksha import pdf_watermark
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from academics.models import Student, Section
from accounts.permissions import IsStaffOrAdmin, is_staff_or_admin
from tenants.mixins import FeatureGatedViewSetMixin, require_organization, scope_by_organization
from tenants.permissions import IsSameTenant
from .pdf_generator import IDCardPDFGenerator


class StudentIDCardView(FeatureGatedViewSetMixin, APIView):
    """GET /id-cards/students/<uuid:student_id>/generate/ -> single card PDF."""
    required_feature = 'id_cards'
    permission_classes = [IsStaffOrAdmin, IsSameTenant]

    def get(self, request, student_id=None):
        organization = require_organization(request)
        student = scope_by_organization(
            Student.objects.select_related('current_section__grade'), request
        ).filter(id=student_id).first()
        if student is None:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        generator = IDCardPDFGenerator(organization=organization)
        pdf_buffer = generator.generate_single(student)

        filename = f"id_card_{student.admission_number}.pdf"
        response = HttpResponse(pdf_watermark.apply(pdf_buffer.getvalue(), pdf_watermark.requested(request)),
                                content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class BulkIDCardView(FeatureGatedViewSetMixin, APIView):
    """POST /id-cards/generate-bulk/ with {section_id} -> combined grid PDF."""
    required_feature = 'id_cards'
    permission_classes = [IsStaffOrAdmin, IsSameTenant]

    def post(self, request):
        organization = require_organization(request)
        section_id = request.data.get('section_id')
        if not section_id:
            return Response({'error': 'section_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            section_id = uuid.UUID(str(section_id))
        except ValueError:
            return Response({'error': 'section_id is not a valid id'}, status=status.HTTP_400_BAD_REQUEST)

        section = Section.objects.filter(
            id=section_id, academic_year__organization=organization
        ).first()
        if section is None:
            return Response({'error': 'Section not found'}, status=status.HTTP_404_NOT_FOUND)

        students = Student.objects.filter(
            current_section=section, status='active', organization=organization
        ).order_by('roll_number', 'first_name')

        if not students.exists():
            return Response(
                {'error': 'No active students found in this section'},
                status=status.HTTP_404_NOT_FOUND
            )

        generator = IDCardPDFGenerator(organization=organization)
        pdf_buffer = generator.generate_bulk(students)

        filename = f"id_cards_{section.full_name}.pdf".replace(' ', '_').replace('/', '_')
        response = HttpResponse(pdf_watermark.apply(pdf_buffer.getvalue(), pdf_watermark.requested(request)),
                                content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


# ---------------------------------------------------------------------------
# ID card records (auto-issued at admission)
# ---------------------------------------------------------------------------
from django.db.models import Q
from rest_framework import mixins, viewsets
from rest_framework.decorators import action

from accounts.permissions import get_role, PARENT, STUDENT
from tenants.mixins import TenantScopedViewSetMixin
from . import services
from .models import IDCard
from .serializers import IDCardSerializer, IDCardStatusSerializer

MAX_BULK = 200


def _parse_ids(request):
    ids = request.data.get('ids')
    if not isinstance(ids, list) or not ids:
        raise ValidationError({'ids': 'A non-empty list of card ids is required.'})
    if len(ids) > MAX_BULK:
        raise ValidationError({'ids': f'At most {MAX_BULK} cards at a time.'})
    try:
        return [uuid.UUID(str(i)) for i in ids]
    except ValueError:
        raise ValidationError({'ids': 'Contains an invalid id.'})


class IDCardViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin,
                    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    /id-cards/cards/  - staff/admin: full access to this school's cards.
    Parents/students may only GET cards of their own child / themselves.
    """
    required_feature = 'id_cards'
    queryset = IDCard.objects.select_related('student__current_section__grade', 'printed_by', 'section__grade')
    permission_classes = [IsAuthenticated, IsSameTenant]
    filterset_fields = ['status', 'student']
    pagination_class = None

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            self.permission_classes = [IsAuthenticated, IsSameTenant]
        else:
            self.permission_classes = [IsStaffOrAdmin, IsSameTenant]
        return super().get_permissions()

    def get_serializer_class(self):
        if get_role(self.request.user) in (PARENT, STUDENT):
            return IDCardStatusSerializer
        return IDCardSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        role = get_role(self.request.user)
        user = self.request.user
        if role in (PARENT, STUDENT):
            if self.request.method != 'GET':
                return qs.none()
            from academics.models_safety import parent_links_q
            qs = qs.filter(
                Q(student__user_profile__user=user)
                | Q(student_id__in=parent_links_q(user.profile).values('student_id'))
            ).distinct()
        elif not is_staff_or_admin(user):
            return qs.none()
        status_param = self.request.query_params.get('status')
        if status_param:
            qs = qs.filter(status__in=status_param.split(','))
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(
                Q(card_number__icontains=search) | Q(student__first_name__icontains=search)
                | Q(student__last_name__icontains=search) | Q(student__admission_number__icontains=search)
            )
        return qs

    def _bulk_cards(self, request):
        ids = _parse_ids(request)
        cards = list(self.get_queryset().filter(id__in=ids))
        return ids, cards

    @action(detail=True, methods=['post'])
    def mark_printed(self, request, pk=None):
        card = self.get_object()
        if not services.mark_printed(card, request.user):
            return Response({'error': f'A {card.status} card cannot be marked printed.'}, status=400)
        card.refresh_from_db()
        return Response(IDCardSerializer(card).data)

    @action(detail=False, methods=['post'], url_path='mark_printed')
    def mark_printed_bulk(self, request):
        ids, cards = self._bulk_cards(request)
        updated = [str(c.id) for c in cards if services.mark_printed(c, request.user)]
        return Response({'updated': updated, 'updated_count': len(updated), 'skipped_count': len(ids) - len(updated)})

    @action(detail=False, methods=['post'])
    def download(self, request):
        """Combined A4 grid PDF for the selected cards; optionally stamps them printed."""
        ids, cards = self._bulk_cards(request)
        cards = [c for c in cards if c.status in IDCard.ACTIVE_STATUSES]
        if not cards:
            return Response({'error': 'No printable cards in selection.'}, status=404)
        organization = require_organization(request)
        generator = IDCardPDFGenerator(organization=organization)
        buffer = generator.generate_bulk([c.student for c in cards])
        if request.data.get('mark_printed'):
            for c in cards:
                services.mark_printed(c, request.user)
        response = HttpResponse(pdf_watermark.apply(buffer.getvalue(), pdf_watermark.requested(request)),
                                content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="id_cards.pdf"'
        return response

    @action(detail=True, methods=['post'])
    def reissue(self, request, pk=None):
        card = self.get_object()
        if card.status not in IDCard.ACTIVE_STATUSES:
            return Response({'error': f'A {card.status} card cannot be reissued.'}, status=400)
        new = services.reissue(card)
        return Response(IDCardSerializer(new).data, status=201)

    @action(detail=True, methods=['post'])
    def revoke(self, request, pk=None):
        card = self.get_object()
        if not services.revoke(card):
            return Response({'error': f'A {card.status} card cannot be revoked.'}, status=400)
        card.refresh_from_db()
        return Response(IDCardSerializer(card).data)
