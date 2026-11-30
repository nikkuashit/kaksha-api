"""
ID Cards App Views

Stateless PDF-generation endpoints (no CRUD model backing an "ID card" -
cards are generated on the fly from Student data). Restricted to staff/admin
since cards carry student PII/photos.
"""
import uuid

from django.http import HttpResponse
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from academics.models import Student, Section
from accounts.permissions import IsStaffOrAdmin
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
            Student.all_objects.select_related('current_section__grade'), request
        ).filter(id=student_id).first()
        if student is None:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        generator = IDCardPDFGenerator(organization=organization)
        pdf_buffer = generator.generate_single(student)

        filename = f"id_card_{student.admission_number}.pdf"
        response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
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

        students = Student.all_objects.filter(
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
        response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
