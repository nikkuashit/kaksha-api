"""
Views for Academics App - Students, Classes, Academic Years, Attendance, Grades
"""

from tenants.audit import audit_batch
from kaksha.private_files import sign_file_url
from kaksha.csv_safe import safe_cell
from datetime import datetime, timedelta
from decimal import Decimal
from collections import defaultdict
import csv
from io import StringIO

from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, BasePermission
from django.db.models import Q, Count, Avg, Max, Min
from django.db import transaction
from django.utils import timezone
from django.http import HttpResponse
from django.core.exceptions import ValidationError

from . import attendance_modes
from .soft_delete import SoftDeleteActionsMixin, deleted_mode
from tenants.mixins import (
    TenantScopedViewSetMixin, scope_by_organization, require_organization,
    ensure_same_organization,
)
from tenants.permissions import IsSameTenant


def _org_sections(request):
    """Sections of the request's school (Section reaches its school via academic_year)."""
    return scope_by_organization(Section.objects.all(), request, 'academic_year__organization')

from .models import (
    AcademicYear, Student, Parent, Subject, Course,
    AttendanceSession, Attendance, AttendanceSettings,
    ExamType, Exam, GradingScale, GradeRange, StudentMark, MarkAuditLog,
    # Phase A models
    GradeType, SchoolSettings, Grade, Section,
    # Phase B models
    StudentEnrollment, StudentPhoto,
    # Phase C models
    ClassTeacher, SubjectTeacher,
    # Room Layout & Seating
    RoomLayout, Desk, SeatingAssignment,
    # Subject Overrides
    SectionSubjectOverride,
    # Parent-Student relationship
    StudentParent,
)
from .serializers import (
    AcademicYearSerializer,
    # GradeType serializers
    GradeTypeSerializer,
    GradeTypeListSerializer,
    StudentListSerializer,
    StudentDetailSerializer,
    StudentCreateSerializer,
    StudentUpdateSerializer,
    StudentCreateResponseSerializer,
    ParentSerializer,
    SubjectSerializer,
    CourseSerializer,
    get_current_academic_year,
    # Attendance serializers
    AttendanceSessionSerializer,
    AttendanceSerializer,
    AttendanceCreateSerializer,
    BulkAttendanceSerializer,
    AttendanceSettingsSerializer,
    # Grades serializers
    ExamTypeSerializer,
    ExamListSerializer,
    ExamDetailSerializer,
    ExamCreateSerializer,
    GradingScaleSerializer,
    GradeRangeSerializer,
    StudentMarkSerializer,
    StudentMarkCreateUpdateSerializer,
    BulkMarksSerializer,
    MarkAuditLogSerializer,
    # Student Admission serializers
    StudentAdmissionSerializer,
    StudentAdmissionResponseSerializer,
    # Phase A serializers - commented out for now, uncomment when using these viewsets
    # SchoolSettingsSerializer,
    # GradeListSerializer,
    # SectionSerializer,
    # Phase B serializers
    StudentEnrollmentSerializer,
    StudentEnrollmentCreateSerializer,
    StudentPhotoSerializer,
    StudentPhotoUploadSerializer,
    # Room Layout & Seating serializers
    RoomLayoutListSerializer,
    RoomLayoutDetailSerializer,
    SeatingAssignmentSerializer,
    SectionSeatingSerializer,
)


# Role-based (UserProfile.role), never Django is_staff
from accounts.permissions import (  # noqa: E402
    IsParent, IsStaffOrAdmin as IsAdminOrStaff, IsStaffOrStudent, IsSchoolAdmin, IsStaffOrAdminOrReadOnly, IsSchoolAdminOrReadOnly,
    get_role, IsStaffAdminOrClerk,
)


def _scoped_section(request, section_id):
    """A Section of the request's school, or None."""
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        return scope_by_organization(
            Section.objects.select_related('grade', 'academic_year'), request, 'academic_year__organization'
        ).filter(id=section_id).first()
    except (DjangoValidationError, ValueError):
        return None


def _scoped_exam(request, exam_id):
    """An Exam of the request's school, or None."""
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        return scope_by_organization(
            Exam.objects.select_related('academic_year', 'section', 'grade', 'subject'),
            request, 'academic_year__organization'
        ).filter(id=exam_id).first()
    except (DjangoValidationError, ValueError):
        return None


class GradeTypeViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for GradeType management - admin configurable grade types.

    Endpoints:
    - GET /grade-types/ - List all grade types
    - GET /grade-types/?active_only=true - List active grade types only
    - GET /grade-types/?category=pre_primary - Filter by category
    - POST /grade-types/ - Create a new grade type
    - GET /grade-types/{id}/ - Get grade type details
    - PUT/PATCH /grade-types/{id}/ - Update grade type
    - DELETE /grade-types/{id}/ - Delete grade type
    - POST /grade-types/initialize_defaults/ - Initialize with default grade types
    """
    queryset = GradeType.objects.all()
    permission_classes = [IsAdminOrStaff]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'short_name', 'description']
    ordering_fields = ['display_order', 'number', 'name']
    ordering = ['display_order', 'number']

    def get_serializer_class(self):
        if self.action == 'list' and self.request.query_params.get('minimal') == 'true':
            return GradeTypeListSerializer
        return GradeTypeSerializer

    def get_permissions(self):
        admin_actions = ('create', 'update', 'partial_update', 'destroy', 'initialize_defaults')
        self.permission_classes = [IsSchoolAdmin] if self.action in admin_actions else [IsAdminOrStaff]
        return super().get_permissions()

    def get_queryset(self):
        queryset = scope_by_organization(GradeType.objects.all(), self.request)

        # Filter by active status
        active_only = self.request.query_params.get('active_only', None)
        if active_only == 'true':
            queryset = queryset.filter(is_active=True)

        # Filter by category
        category = self.request.query_params.get('category', None)
        if category:
            queryset = queryset.filter(category=category)

        return queryset.order_by('display_order', 'number')

    @action(detail=False, methods=['post'])
    def initialize_defaults(self, request):
        """
        Initialize the database with default grade types.
        Only creates grade types that don't already exist (by number).
        """
        organization = require_organization(request)
        created_count = 0
        skipped_count = 0
        default_grade_types = GradeType.get_default_grade_types()

        for grade_type_data in default_grade_types:
            number = grade_type_data['number']
            if not GradeType.all_objects.filter(organization=organization, number=number).exists():
                GradeType.all_objects.create(organization=organization, **grade_type_data)
                created_count += 1
            else:
                skipped_count += 1

        return Response({
            'status': 'success',
            'created': created_count,
            'skipped': skipped_count,
            'message': f'Created {created_count} grade types, skipped {skipped_count} existing ones.'
        })

    @action(detail=False, methods=['get'])
    def categories(self, request):
        """Get available category choices for grade types."""
        return Response({
            'categories': [
                {'value': choice[0], 'label': choice[1]}
                for choice in GradeType.CATEGORY_CHOICES
            ]
        })


class StudentViewSet(SoftDeleteActionsMixin, TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Student management. DELETE is a soft delete; POST <id>/restore/ undoes it (admin)."""
    permission_classes = [IsAdminOrStaff]
    soft_delete_label = 'student'

    def get_permissions(self):
        if self.action in ('destroy', 'restore'):
            self.permission_classes = [IsSchoolAdmin]
        else:
            # staff/admin as before; counsellor read-only, clerk read+create/update
            from accounts.permissions import StudentDirectoryAccess
            self.permission_classes = [StudentDirectoryAccess]
        return super().get_permissions()

    def finalize_response(self, request, response, *args, **kwargs):
        # field-level permission: medical fields only for admin/nurse (+ staff, parents as before)
        from .field_perms import strip_medical_from_response
        response = super().finalize_response(request, response, *args, **kwargs)
        if getattr(response, 'data', None) is not None and request.user.is_authenticated:
            strip_medical_from_response(response, request.user)
        return response

    def get_serializer_class(self):
        if self.action == 'create':
            return StudentCreateSerializer
        elif self.action in ['update', 'partial_update']:
            return StudentUpdateSerializer
        elif self.action == 'retrieve':
            return StudentDetailSerializer
        return StudentListSerializer

    def get_queryset(self):
        mode = deleted_mode(self.request, self.action)
        base = Student.all_objects if mode else Student.objects
        queryset = base.select_related(
            'current_section', 'current_section__grade', 'academic_year', 'user_profile', 'user_profile__user'
        ).all()
        if mode:
            queryset = scope_by_organization(queryset, self.request)
            if mode == 'only':
                queryset = queryset.filter(deleted_at__isnull=False)

        # Filters
        current_section = self.request.query_params.get('current_section', None)
        academic_year = self.request.query_params.get('academic_year', None)
        status_filter = self.request.query_params.get('status', None)
        gender = self.request.query_params.get('gender', None)
        search = self.request.query_params.get('search', None)
        rte = self.request.query_params.get('rte', '')

        if rte.lower() in ('1', 'true', 'yes') and get_role(self.request.user) in ('school_admin', 'super_admin', 'clerk'):
            queryset = queryset.filter(admission_category_tag__is_rte=True)
        if current_section:
            queryset = queryset.filter(current_section_id=current_section)
        if academic_year:
            from .year_scope import year_is_past
            if year_is_past(self.request, academic_year):
                # A past year's class list is its ENROLLMENT history: Student.academic_year only points at the latest year
                queryset = queryset.filter(enrollments__academic_year_id=academic_year).distinct()
            else:
                queryset = queryset.filter(academic_year_id=academic_year)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if gender:
            queryset = queryset.filter(gender=gender)
        if search:
            queryset = queryset.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(admission_number__icontains=search) |
                Q(roll_number__icontains=search) |
                Q(email__icontains=search)
            )

        return queryset.order_by('first_name', 'last_name')

    def list(self, request, *args, **kwargs):
        """Under a past academic year each student is shown in the section, with the roll number, of THAT year."""
        response = super().list(request, *args, **kwargs)
        year = getattr(request, 'academic_year', None) or self._named_past_year(request)
        rows = response.data.get('results') if isinstance(response.data, dict) else None
        if year is not None and rows:
            from .models import StudentEnrollment
            enrolled = {str(e.student_id): e for e in StudentEnrollment.objects.filter(
                student_id__in=[r['id'] for r in rows], academic_year=year).select_related('section__grade')}
            for row in rows:
                e = enrolled.get(str(row['id']))
                if e is not None:
                    row['current_section'] = str(e.section_id) if e.section_id else None
                    row['section_name'] = e.section.full_name if e.section_id else ''
                    row['roll_number'] = e.roll_number
            response.data['academic_year_view'] = {'id': str(year.pk), 'name': year.name}
        return response

    @staticmethod
    def _named_past_year(request):
        from .models import AcademicYear
        from .year_scope import year_is_past
        year_id = request.query_params.get('academic_year')
        if year_id and year_is_past(request, year_id):
            return AcademicYear.all_objects.filter(pk=year_id).first()
        return None

    def create(self, request, *args, **kwargs):
        """Create a new student with auto-generated credentials"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from .duplicates import duplicate_conflict
        conflict = duplicate_conflict(request, request.organization, serializer.validated_data)
        if conflict is not None:
            return conflict
        student = serializer.save(organization=request.organization)

        # Return response with generated credentials
        response_serializer = StudentCreateResponseSerializer(student)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """Update student information"""
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        student = serializer.save()

        return Response(StudentDetailSerializer(student).data)

    @action(detail=True, methods=['post'], url_path='reset-password')
    def reset_password(self, request, pk=None):
        """Reset student password to default (username123)"""
        student = self.get_object()

        if not student.user_profile or not student.user_profile.user:
            return Response(
                {'error': 'Student does not have a user account'},
                status=status.HTTP_400_BAD_REQUEST
            )

        user = student.user_profile.user
        new_password = f"{user.username}123"
        user.set_password(new_password)
        user.save()

        # Set must_change_password flag
        student.user_profile.must_change_password = True
        student.user_profile.save()

        return Response({
            'message': 'Password reset successfully',
            'username': user.username,
            'password': new_password,
            'must_change_password': True
        })

    @action(detail=False, methods=['get'])
    def by_section(self, request):
        """Get students grouped by section"""
        section_id = request.query_params.get('section_id')
        if not section_id:
            return Response(
                {'error': 'section_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        students = self.get_queryset().filter(current_section_id=section_id)
        serializer = StudentListSerializer(students, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='upload-photo')
    def upload_photo(self, request, pk=None):
        """
        Upload a photo for a student.

        Request body (multipart/form-data):
        {
            "image": <file>,
            "academic_year_id": "<id>"  // Optional: defaults to current academic year
        }

        The photo will be created with status='pending' and require admin approval.
        """
        from .models import StudentPhoto, AcademicYear
        from .serializers import StudentPhotoUploadSerializer, StudentPhotoSerializer

        student = self.get_object()

        # Get academic year (use current if not provided)
        academic_year_id = request.data.get('academic_year_id')
        if not academic_year_id:
            try:
                academic_year = AcademicYear.objects.get(is_current=True)
                academic_year_id = academic_year.id
            except AcademicYear.DoesNotExist:
                return Response(
                    {'error': 'No current academic year found'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Prepare data for serializer
        data = {
            'student': student.id,
            'academic_year': academic_year_id,
            'image': request.data.get('image'),
        }

        serializer = StudentPhotoUploadSerializer(data=data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        photo = serializer.save()

        response_serializer = StudentPhotoSerializer(photo)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='photos')
    def get_photos(self, request, pk=None):
        """Get all photos for a student"""
        from .models import StudentPhoto
        from .serializers import StudentPhotoSerializer

        student = self.get_object()
        photos = StudentPhoto.objects.filter(student=student).order_by('-uploaded_at')

        serializer = StudentPhotoSerializer(photos, many=True, context={'request': request})
        return Response({
            'count': photos.count(),
            'photos': serializer.data
        })

    @action(detail=True, methods=['get'], url_path='certificate-eligibility')
    def certificate_eligibility(self, request, pk=None):
        """
        Check if student is eligible for certificate generation.

        Verifies:
        - Fee clearance status
        - Active enrollment
        - Any pending dues

        Returns:
        {
            "eligible": true/false,
            "reasons": ["Fee dues pending: Rs. 5000"],
            "fee_status": {
                "total_fees": 50000,
                "total_paid": 45000,
                "total_due": 5000,
                "is_cleared": false
            }
        }
        """
        from fees.models import StudentFee
        from django.db.models import Sum

        student = self.get_object()
        reasons = []

        # Check active enrollment
        if student.status != 'active':
            reasons.append(f"Student status is {student.get_status_display()}, must be active")

        # Check fee clearance
        fee_summary = StudentFee.objects.filter(
            student=student,
            academic_year=student.academic_year
        ).aggregate(
            total_fees=Sum('total_amount'),
            total_paid=Sum('amount_paid'),
            total_due=Sum('amount_due')
        )

        total_fees = fee_summary['total_fees'] or Decimal('0.00')
        total_paid = fee_summary['total_paid'] or Decimal('0.00')
        total_due = fee_summary['total_due'] or Decimal('0.00')

        is_cleared = total_due == Decimal('0.00')

        if not is_cleared:
            reasons.append(f"Fee dues pending: Rs. {total_due}")

        # Overall eligibility
        eligible = len(reasons) == 0

        return Response({
            'eligible': eligible,
            'reasons': reasons,
            'fee_status': {
                'total_fees': float(total_fees),
                'total_paid': float(total_paid),
                'total_due': float(total_due),
                'is_cleared': is_cleared
            },
            'student': {
                'id': str(student.id),
                'admission_number': student.admission_number,
                'name': f"{student.first_name} {student.last_name}",
                'status': student.status
            }
        })


class ParentViewSet(SoftDeleteActionsMixin, TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Parent management. DELETE is a soft delete; POST <id>/restore/ undoes it (admin)."""
    soft_delete_label = 'parent'
    throttle_scope = None            # the reveal action sets its own scope
    queryset = Parent.objects.all()
    serializer_class = ParentSerializer
    # Note: permission_classes removed from class level to enable action-specific permissions
    # All CRUD operations will require explicit permission_classes in get_permissions()

    def get_permissions(self):
        """
        Override to allow parent users to access their own data.
        - my_children and link_student: Any authenticated user (parent role checked in action)
        - All other actions: Admin/Staff only
        """
        if self.action in ['my_children', 'link_student']:
            self.permission_classes = [IsAuthenticated]
        elif self.action in ('destroy', 'restore'):
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAdminOrStaff]
        return super().get_permissions()

    def _own_parent_record(self, request, link_profile=False):
        """The Parent row of the logged-in parent (same school only), or None."""
        profile = request.user.profile
        organization = getattr(request, 'organization', None)
        parent = Parent.all_objects.filter(user_profile=profile, deleted_at__isnull=True).first()
        if parent is None and request.user.email:
            # Fallback by e-mail: only a record of the same school, not yet linked to a login
            parent = Parent.all_objects.filter(
                email__iexact=request.user.email, is_active=True,
                organization=organization, user_profile__isnull=True, deleted_at__isnull=True,
            ).first()
            if parent is not None and link_profile:
                parent.user_profile = profile
                parent.save()
        return parent

    def get_queryset(self):
        mode = deleted_mode(self.request, self.action)
        queryset = scope_by_organization(
            (Parent.all_objects if mode else Parent.objects).prefetch_related('students').all(), self.request)
        if mode == 'only':
            queryset = queryset.filter(deleted_at__isnull=False)

        is_active = self.request.query_params.get('is_active', None)
        search = self.request.query_params.get('search', None)
        student_id = self.request.query_params.get('student', None)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        if search:
            from accounts import field_policy
            match = Q(first_name__icontains=search) | Q(last_name__icontains=search)
            if field_policy.access(self.request.user, 'parent.contact') == field_policy.FULL:
                match |= Q(email__icontains=search) | Q(phone__icontains=search)
            # a role that only sees masked numbers must not be able to find a number by searching for it
            queryset = queryset.filter(match)
        if student_id:
            queryset = queryset.filter(students__id=student_id)

        return queryset.order_by('first_name', 'last_name')

    def finalize_response(self, request, response, *args, **kwargs):
        """Phone numbers and e-mail follow accounts.field_policy (teachers see them masked)."""
        from accounts import field_policy
        response = super().finalize_response(request, response, *args, **kwargs)
        if (getattr(response, 'data', None) is not None and 200 <= response.status_code < 300
                and getattr(self, 'action', None) not in ('my_children', 'reveal_contact')):
            field_policy.apply(response.data, request.user, 'parent.contact')
        return response

    @action(detail=True, methods=['post'], url_path='reveal-contact', throttle_scope='reveal_contact')
    def reveal_contact(self, request, pk=None):
        """Show ONE guardian's real phone numbers and e-mail to a role that normally sees them masked. Audited with the
        ids only (never the numbers) and throttled."""
        from accounts import field_policy
        from tenants.audit import record_audit
        parent = self.get_object()
        if not field_policy.may_reveal(request.user, 'parent.contact') and field_policy.access(
                request.user, 'parent.contact') != field_policy.FULL:
            return Response({'detail': 'You may not view contact details.'}, status=status.HTTP_403_FORBIDDEN)
        record_audit(request, parent.organization, 'reveal_contact', parent, extra={'parent_id': str(parent.pk)})
        return Response({'phone': parent.phone, 'alternate_phone': parent.alternate_phone, 'email': parent.email})

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def my_children(self, request):
        """
        Get children (students) associated with the logged-in parent.
        Returns list of students linked to the parent's user profile.
        """
        user = request.user

        # Check if user has a profile with parent role
        if not hasattr(user, 'profile'):
            return Response(
                {'error': 'User profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        profile = user.profile
        if profile.role != 'parent':
            return Response(
                {'error': 'This endpoint is only for parent users'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Find the Parent record associated with this user profile
        parent = self._own_parent_record(request)
        if parent is None:
            return Response(
                {'children': [], 'message': 'No children found for this parent'},
                status=status.HTTP_200_OK
            )

        # Get all active students linked to this parent
        from .models_safety import relationship_active_q
        students = Student.objects.filter(
            pk__in=StudentParent.objects.filter(
                relationship_active_q(), parent=parent, portal_access=True,
            ).values('student_id'),
            status='active',
        ).select_related('current_section', 'current_section__grade')
        serializer = StudentListSerializer(students, many=True)

        return Response({
            'children': serializer.data,
            'parent_name': f"{parent.first_name} {parent.last_name}",
            'count': students.count()
        })

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated], url_path='link-student')
    def link_student(self, request):
        """
        Link an existing student to the logged-in parent's account.

        Request body:
        - admission_number: Student's admission number (required)
        - date_of_birth: Student's date of birth for verification (required, format: YYYY-MM-DD)
        - relation: Parent's relation to student (optional, defaults to parent record's relation)

        Returns the linked student's information on success.
        """
        user = request.user

        # Check if user has a profile with parent role
        if not hasattr(user, 'profile'):
            return Response(
                {'error': 'User profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        profile = user.profile
        if profile.role != 'parent':
            return Response(
                {'error': 'This endpoint is only for parent users'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Get request data
        admission_number = request.data.get('admission_number', '').strip()
        date_of_birth = request.data.get('date_of_birth', '').strip()

        if not admission_number:
            return Response(
                {'error': 'Admission number is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not date_of_birth:
            return Response(
                {'error': 'Date of birth is required for verification'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Find the Parent record associated with this user profile
        parent = self._own_parent_record(request, link_profile=True)
        if parent is None:
            return Response(
                {'error': 'Parent record not found. Please contact school administration.'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Find the student by admission number (only in the parent's own school)
        student = scope_by_organization(
            Student.objects.all(), request
        ).filter(admission_number__iexact=admission_number).first()
        if student is None:
            return Response(
                {'error': 'No student found with this admission number'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Verify date of birth matches
        from datetime import datetime
        try:
            dob = datetime.strptime(date_of_birth, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Invalid date format. Please use YYYY-MM-DD'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if student.date_of_birth != dob:
            return Response(
                {'error': 'Date of birth does not match student records'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if student is already linked to this parent
        if StudentParent.objects.filter(student=student, parent=parent).exists():
            return Response(
                {'error': 'This student is already linked to your account'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if student is active
        if student.status != 'active':
            return Response(
                {'error': 'This student is not currently active'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create the link
        is_primary = not parent.students.exists()  # First child becomes primary
        StudentParent.objects.create(
            student=student,
            parent=parent,
            is_primary=is_primary
        )

        # Return success with student details
        serializer = StudentListSerializer(student)
        return Response({
            'message': f'Successfully linked {student.first_name} {student.last_name} to your account',
            'student': serializer.data,
            'is_primary': is_primary
        }, status=status.HTTP_201_CREATED)


class SubjectViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Subject management"""
    queryset = Subject.objects.all()
    serializer_class = SubjectSerializer
    permission_classes = [IsAdminOrStaff]

    def get_queryset(self):
        queryset = scope_by_organization(Subject.objects.all(), self.request)
        is_active = self.request.query_params.get('is_active', None)
        search = self.request.query_params.get('search', None)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) |
                Q(code__icontains=search)
            )

        return queryset.order_by('name')


class CourseViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Course management"""
    queryset = Course.objects.all()
    serializer_class = CourseSerializer
    permission_classes = [IsAdminOrStaff]
    tenant_lookup = 'academic_year__organization'

    def get_queryset(self):
        queryset = scope_by_organization(Course.objects.select_related(
            'section', 'section__grade', 'subject', 'teacher', 'academic_year'
        ).all(), self.request, self.tenant_lookup)

        section_id = self.request.query_params.get('section', None)
        subject_id = self.request.query_params.get('subject', None)
        teacher_id = self.request.query_params.get('teacher', None)
        academic_year = self.request.query_params.get('academic_year', None)
        is_active = self.request.query_params.get('is_active', None)

        if section_id:
            queryset = queryset.filter(section_id=section_id)
        if subject_id:
            queryset = queryset.filter(subject_id=subject_id)
        if teacher_id:
            queryset = queryset.filter(teacher_id=teacher_id)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('section__grade__number', 'subject__name')


# =============================================================================
# ATTENDANCE VIEWSETS
# =============================================================================

class AttendanceSessionViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for AttendanceSession management"""
    queryset = AttendanceSession.objects.all()
    serializer_class = AttendanceSessionSerializer
    permission_classes = [IsAdminOrStaff]

    def get_permissions(self):
        # Configuration: staff may read, only school admins may change it
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsAdminOrStaff]
        return super().get_permissions()

    def get_queryset(self):
        queryset = scope_by_organization(AttendanceSession.objects.all(), self.request)
        is_active = self.request.query_params.get('is_active', None)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('display_order', 'name')


def _attendance_settings(request, create=False):
    """The request school's attendance settings row (one per school)."""
    organization = getattr(request, 'organization', None)
    if organization is None:
        return None
    row = AttendanceSettings.all_objects.filter(organization=organization).first()
    if row is None and create:
        row = AttendanceSettings.all_objects.create(organization=organization)
    return row


class AttendanceSettingsViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for AttendanceSettings management (one row per school)"""
    queryset = AttendanceSettings.objects.all()
    serializer_class = AttendanceSettingsSerializer
    permission_classes = [IsAdminOrStaff]

    def get_permissions(self):
        # Configuration: staff may read, only school admins may change it
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsAdminOrStaff]
        return super().get_permissions()

    def get_queryset(self):
        # Make sure the school has its settings row, then list only that one
        if self.request.user.is_authenticated:
            _attendance_settings(self.request, create=True)
        return scope_by_organization(AttendanceSettings.objects.all(), self.request)

    def perform_create(self, serializer):
        # POST on a school that already has settings updates them instead of adding a 2nd row
        organization = require_organization(self.request)
        existing = _attendance_settings(self.request)
        if existing is not None:
            for key, value in serializer.validated_data.items():
                setattr(existing, key, value)
            existing.save()
            serializer.instance = existing
        else:
            serializer.save(organization=organization)


def _attendance_lookup(session, period):
    """update_or_create key: a period mark is unique per (student, date, period), a daily one per session."""
    return {'period': period} if period else {'period': None, 'session': session}


class AttendanceViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Attendance management with analytics"""
    permission_classes = [IsAdminOrStaff]
    tenant_lookup = 'student__organization'
    queryset = Attendance.objects.all()

    def get_permissions(self):
        # A student may LIST their own attendance (and nothing else on this resource).
        if self.action == 'list':
            self.permission_classes = [IsStaffOrStudent]
        else:
            self.permission_classes = [IsAdminOrStaff]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == 'create':
            return AttendanceCreateSerializer
        return AttendanceSerializer

    def list(self, request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role != 'student':
            return super().list(request, *args, **kwargs)
        return self._list_own_attendance(request, profile)

    def _list_own_attendance(self, request, profile):
        """Student self-view: only the caller's own student record, one derived status per day."""
        student = getattr(profile, 'student_record', None)
        organization = getattr(request, 'organization', None)
        if student is None or student.organization_id != profile.organization_id or (
                organization is not None and student.organization_id != organization.id):
            return Response({'count': 0, 'next': None, 'previous': None, 'results': []})
        # Any student/student_id filter in the query is ignored: it is always the caller.
        qs = Attendance.objects.filter(student=student)
        p = request.query_params
        try:
            if p.get('date'):
                qs = qs.filter(date=p['date'])
            if p.get('date_from'):
                qs = qs.filter(date__gte=p['date_from'])
            if p.get('date_to'):
                qs = qs.filter(date__lte=p['date_to'])
        except (ValidationError, ValueError):
            return Response({'error': 'Invalid date filter'}, status=status.HTTP_400_BAD_REQUEST)
        days = attendance_modes.day_objects(qs, student.organization, newest_first=True)
        results = [{
            'id': f'{student.id}:{d.date.isoformat()}',
            'student': str(student.id),
            'section': str(d.section_id) if d.section_id else None,
            'date': d.date.isoformat(),
            'status': d.status,
            'present_periods': d.present_periods,
            'total_periods': d.total_periods,
        } for d in days]
        return Response({'count': len(results), 'next': None, 'previous': None, 'results': results})

    def get_queryset(self):
        queryset = scope_by_organization(Attendance.objects.select_related(
            'student', 'section', 'session', 'academic_year', 'marked_by', 'period'
        ).all(), self.request, self.tenant_lookup)

        # Apply filters
        class_id = self.request.query_params.get('class', None)
        date = self.request.query_params.get('date', None)
        date_from = self.request.query_params.get('date_from', None)
        date_to = self.request.query_params.get('date_to', None)
        status_filter = self.request.query_params.get('status', None)
        student_id = self.request.query_params.get('student', None)
        session_id = self.request.query_params.get('session', None)
        period_param = self.request.query_params.get('period', None)
        academic_year = self.request.query_params.get('academic_year', None)

        if class_id:
            queryset = queryset.filter(section_id=class_id)
        if date:
            queryset = queryset.filter(date=date)
        if date_from and date_to:
            queryset = queryset.filter(date__range=[date_from, date_to])
        elif date_from:
            queryset = queryset.filter(date__gte=date_from)
        elif date_to:
            queryset = queryset.filter(date__lte=date_to)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if student_id:
            queryset = queryset.filter(student_id=student_id)
        if session_id:
            queryset = queryset.filter(session_id=session_id)
        if period_param:
            queryset = queryset.filter(period_id=period_param)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        return queryset.order_by('-date', 'student__roll_number')

    def get_staff_classes(self, user_profile):
        """Get classes accessible to a staff member"""
        teacher_classes = Section.objects.filter(class_teacher=user_profile, is_active=True)
        course_classes = Section.objects.filter(
            courses__teacher=user_profile,
            courses__is_active=True
        )
        return (teacher_classes | course_classes).distinct()

    @action(detail=False, methods=['post'], url_path='bulk-create')
    def bulk_create(self, request):
        """Mark attendance for multiple students at once"""
        require_organization(request)
        serializer = BulkAttendanceSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        section_id = data['section_id']
        date = data['date']
        session_id = data.get('session_id')
        records = data['attendance_records']

        try:
            section_obj = _org_sections(request).get(id=section_id)
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            session = scope_by_organization(AttendanceSession.objects.all(), request).get(id=session_id) if session_id else None
            marked_by = request.user.profile if hasattr(request.user, 'profile') else None
        except (Section.DoesNotExist, AttendanceSession.DoesNotExist):
            return Response({'error': 'Section or attendance session not found'}, status=status.HTTP_400_BAD_REQUEST)

        period, mode_error, mode_status = attendance_modes.resolve_marking_period(
            request, request.organization, section_obj, date, data.get('period'))
        if mode_error:
            return Response({'error': mode_error, 'detail': mode_error}, status=mode_status)

        # Every student must belong to this section (and so to this school)
        wanted = {r['student_id'] for r in records}
        in_section = set(
            Student.objects.filter(id__in=wanted, current_section=section_obj).values_list('id', flat=True)
        )
        outsiders = wanted - in_section
        if outsiders:
            return Response(
                {'error': 'Some students do not belong to this section',
                 'student_ids': sorted(str(s) for s in outsiders)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = 0
        updated_count = 0

        with transaction.atomic(), audit_batch(request, 'attendance bulk-create',
                                               extra={'date': str(date), 'mode': 'period' if period else 'daily'}):
            for record in records:
                student_id = record['student_id']
                attendance_status = record['status']
                remarks = record.get('remarks', '')

                attendance, created = Attendance.objects.update_or_create(
                    student_id=student_id,
                    date=date,
                    **_attendance_lookup(session, period),
                    defaults={
                        **({'session': session} if period else {}),
                        'section': section_obj,
                        'academic_year': academic_year,
                        'status': attendance_status,
                        'remarks': remarks,
                        'marked_by': marked_by
                    }
                )
                if created:
                    created_count += 1
                else:
                    updated_count += 1

        return Response({
            'message': 'Attendance marked successfully',
            'created': created_count,
            'updated': updated_count
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='mark-all-present')
    def mark_all_present(self, request):
        """Mark all students in a class as present"""
        class_id = request.data.get('class_id')
        date = request.data.get('date')
        session_id = request.data.get('session_id')

        if not class_id or not date:
            return Response(
                {'error': 'class_id and date are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        require_organization(request)
        try:
            section_obj = _org_sections(request).get(id=class_id)
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            session = scope_by_organization(AttendanceSession.objects.all(), request).get(id=session_id) if session_id else None
            marked_by = request.user.profile if hasattr(request.user, 'profile') else None
        except (Section.DoesNotExist, AttendanceSession.DoesNotExist, ValueError, ValidationError):
            return Response({'error': 'Invalid class_id or session_id'}, status=status.HTTP_400_BAD_REQUEST)

        from django.utils.dateparse import parse_date
        try:
            date_obj = parse_date(str(date))
        except ValueError:
            date_obj = None
        if date_obj is None:
            return Response({'error': 'date must be YYYY-MM-DD'}, status=status.HTTP_400_BAD_REQUEST)
        period, mode_error, mode_status = attendance_modes.resolve_marking_period(
            request, request.organization, section_obj, date_obj, request.data.get('period'))
        if mode_error:
            return Response({'error': mode_error, 'detail': mode_error}, status=mode_status)

        students = Student.objects.filter(current_section=section_obj, status='active')
        count = 0

        with transaction.atomic(), audit_batch(request, 'attendance mark-all-present',
                                               extra={'date': str(date), 'mode': 'period' if period else 'daily'}):
            for student in students:
                Attendance.objects.update_or_create(
                    student=student,
                    date=date_obj,
                    **_attendance_lookup(session, period),
                    defaults={
                        **({'session': session} if period else {}),
                        'section': section_obj,
                        'academic_year': academic_year,
                        'status': 'present',
                        'marked_by': marked_by
                    }
                )
                count += 1

        return Response({
            'message': f'All {count} students marked as present',
            'count': count
        })

    @action(detail=False, methods=['get'], url_path='by-class')
    def by_class(self, request):
        """Get attendance for a class on a specific date"""
        class_id = request.query_params.get('class_id')
        date = request.query_params.get('date')
        session_id = request.query_params.get('session_id')
        period_id = request.query_params.get('period_id')

        if not class_id or not date:
            return Response(
                {'error': 'class_id and date are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # The class must exist in this school
        try:
            section_obj = _org_sections(request).get(id=class_id)
        except (Section.DoesNotExist, ValueError, ValidationError):
            return Response({'error': 'Class not found'}, status=status.HTTP_404_NOT_FOUND)

        queryset = self.get_queryset().filter(
            section_id=class_id,
            date=date
        )
        if period_id:
            queryset = queryset.filter(period_id=period_id)
        elif session_id:
            # Include records with the specified session OR records with no session
            # (for backwards compatibility with data saved before session was required)
            from django.db.models import Q
            queryset = queryset.filter(Q(session_id=session_id) | Q(session__isnull=True))

        # (section was already validated above)

        # Get seating assignments for this section, ordered by desk position
        seating_assignments = SeatingAssignment.objects.filter(
            section=section_obj
        ).select_related('student', 'desk').order_by('desk__row', 'desk__column', 'position')

        # Create a map of student_id -> seating info
        seating_map = {}
        for sa in seating_assignments:
            seating_map[str(sa.student_id)] = {
                'desk_row': sa.desk.row,
                'desk_column': sa.desk.column,
                'desk_position': sa.position,
            }

        # Get all active students
        all_students = Student.objects.filter(
            current_section=section_obj, status='active'
        )

        # Separate students with seating from those without
        students_with_seating = []
        students_without_seating = []
        for student in all_students:
            if str(student.id) in seating_map:
                students_with_seating.append(student)
            else:
                students_without_seating.append(student)

        # Sort students with seating by their seating order
        students_with_seating.sort(key=lambda s: (
            seating_map[str(s.id)]['desk_row'],
            seating_map[str(s.id)]['desk_column'],
            seating_map[str(s.id)]['desk_position']
        ))

        # Sort students without seating by roll number
        students_without_seating.sort(key=lambda s: (s.roll_number or '', s.first_name))

        # Combine: seated students first, then unseated
        ordered_students = students_with_seating + students_without_seating

        # Create a map of existing attendance
        attendance_map = {}
        by_student = defaultdict(list)
        for a in queryset:
            attendance_map[str(a.student_id)] = a
            by_student[a.student_id].append(a)
        if not period_id:
            # Period-by-period marks collapse into one derived day status per student
            from types import SimpleNamespace
            threshold = attendance_modes.get_threshold(getattr(request, 'organization', None))
            for sid, rows in by_student.items():
                period_rows = [a for a in rows if a.period_id]
                if period_rows:
                    derived = attendance_modes.derive_day_status([a.status for a in period_rows], threshold)
                    attendance_map[str(sid)] = SimpleNamespace(status=derived['status'], remarks='', id=None)

        # Approved student leave that day (one query): informational, never changes a mark
        from django.utils.dateparse import parse_date as _parse_date
        from student_leave.services import covered_student_ids
        try:
            leave_day = _parse_date(str(date))
        except ValueError:
            leave_day = None
        on_leave_ids = covered_student_ids(
            getattr(request, 'organization', None), leave_day, [s.id for s in ordered_students])

        # Build response with all students
        result = []
        for student in ordered_students:
            attendance = attendance_map.get(str(student.id))
            seating = seating_map.get(str(student.id))
            # Get student photo URL
            photo_url = None
            photo = student.photos.filter(is_current=True, status='approved').first()
            if photo and photo.image:
                photo_url = sign_file_url(request, photo.image)
            result.append({
                'student_id': str(student.id),
                'student_name': f"{student.first_name} {student.last_name}",
                'roll_number': student.roll_number,
                'photo_url': photo_url,
                'gender': student.gender,
                'desk_row': seating['desk_row'] if seating else None,
                'desk_column': seating['desk_column'] if seating else None,
                'desk_position': seating['desk_position'] if seating else None,
                'status': attendance.status if attendance else None,
                'remarks': attendance.remarks if attendance else '',
                'attendance_id': str(attendance.id) if attendance else None,
                'on_leave': str(student.id) in on_leave_ids,
            })

        return Response({
            'class_id': class_id,
            'class_name': section_obj.name,
            'date': date,
            'total_students': len(result),
            'marked_count': len([r for r in result if r['status']]),
            'students': result
        })

    @action(detail=False, methods=['get'], url_path='analytics/daily')
    def analytics_daily(self, request):
        """Get daily attendance analytics"""
        date = request.query_params.get('date', timezone.localdate().isoformat())
        class_id = request.query_params.get('class_id')

        queryset = self.get_queryset().filter(date=date)
        if class_id:
            queryset = queryset.filter(section_id=class_id)

        recs = attendance_modes.day_records(queryset, getattr(request, 'organization', None))
        total = len(recs)
        status_distribution = dict(attendance_modes.count_statuses(recs))
        present_count = status_distribution.get('present', 0) + status_distribution.get('late', 0)
        attendance_percentage = (present_count / total * 100) if total > 0 else 0

        return Response({
            'mode': attendance_modes.get_mode(getattr(request, 'organization', None)),
            'date': date,
            'total_students': total,
            'attendance_percentage': round(attendance_percentage, 2),
            'status_distribution': status_distribution
        })

    @action(detail=False, methods=['get'], url_path='analytics/weekly')
    def analytics_weekly(self, request):
        """Get weekly attendance trends"""
        date_str = request.query_params.get('date', timezone.localdate().isoformat())
        class_id = request.query_params.get('class_id')

        try:
            date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response({'error': 'Invalid date format'}, status=status.HTTP_400_BAD_REQUEST)

        # Get start of week (Monday)
        start_of_week = date - timedelta(days=date.weekday())
        end_of_week = start_of_week + timedelta(days=6)

        queryset = self.get_queryset().filter(date__range=[start_of_week, end_of_week])
        if class_id:
            queryset = queryset.filter(section_id=class_id)

        # Daily breakdown (one derived status per student per day)
        recs = attendance_modes.day_records(queryset, getattr(request, 'organization', None))
        by_day = defaultdict(list)
        for r in recs:
            by_day[r['date']].append(r)
        daily_data = []
        for i in range(7):
            day = start_of_week + timedelta(days=i)
            c = attendance_modes.count_statuses(by_day.get(day, []))
            total = sum(c.values())
            present = c['present'] + c['late']
            percentage = (present / total * 100) if total > 0 else 0

            daily_data.append({
                'date': day.isoformat(),
                'day': day.strftime('%A'),
                'total': total,
                'present': present,
                'absent': c['absent'],
                'late': c['late'],
                'excused': c['excused'],
                'percentage': round(percentage, 2)
            })

        # Overall stats
        total = len(recs)
        present = sum(1 for r in recs if attendance_modes.is_present(r))
        avg_percentage = (present / total * 100) if total > 0 else 0

        return Response({
            'period': {
                'from': start_of_week.isoformat(),
                'to': end_of_week.isoformat()
            },
            'total_records': total,
            'average_attendance_percentage': round(avg_percentage, 2),
            'daily_breakdown': daily_data
        })

    @action(detail=False, methods=['get'], url_path='analytics/monthly')
    def analytics_monthly(self, request):
        """Get monthly attendance report"""
        month = request.query_params.get('month', timezone.localdate().month)
        year = request.query_params.get('year', timezone.localdate().year)
        class_id = request.query_params.get('class_id')

        try:
            month = int(month)
            year = int(year)
        except ValueError:
            return Response({'error': 'Invalid month or year'}, status=status.HTTP_400_BAD_REQUEST)

        from calendar import monthrange
        _, last_day = monthrange(year, month)
        start_date = datetime(year, month, 1).date()
        end_date = datetime(year, month, last_day).date()

        queryset = self.get_queryset().filter(date__range=[start_date, end_date])
        if class_id:
            queryset = queryset.filter(section_id=class_id)

        # Calculate working days (exclude weekends - Saturday, Sunday)
        working_days = 0
        current = start_date
        while current <= end_date:
            if current.weekday() < 5:  # Monday to Friday
                working_days += 1
            current += timedelta(days=1)

        # Status distribution (one derived status per student per day)
        recs = attendance_modes.day_records(queryset, getattr(request, 'organization', None))
        status_distribution = dict(attendance_modes.count_statuses(recs))

        total = len(recs)
        present = status_distribution.get('present', 0) + status_distribution.get('late', 0)
        avg_percentage = (present / total * 100) if total > 0 else 0

        return Response({
            'period': {
                'month': month,
                'year': year,
                'from': start_date.isoformat(),
                'to': end_date.isoformat()
            },
            'working_days': working_days,
            'total_records': total,
            'average_attendance_percentage': round(avg_percentage, 2),
            'status_distribution': status_distribution
        })

    @action(detail=False, methods=['get'], url_path='analytics/class-wise')
    def analytics_class_wise(self, request):
        """Get class-wise attendance comparison"""
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')

        if not date_from or not date_to:
            # Default to current month
            today = timezone.localdate()
            date_from = today.replace(day=1).isoformat()
            from calendar import monthrange
            _, last_day = monthrange(today.year, today.month)
            date_to = today.replace(day=last_day).isoformat()

        queryset = self.get_queryset().filter(date__range=[date_from, date_to])

        # Group by class (one derived status per student per day)
        recs = attendance_modes.day_records(queryset, getattr(request, 'organization', None))
        by_section = defaultdict(list)
        for r in recs:
            by_section[r['section_id']].append(r)
        section_names = dict(Section.objects.filter(id__in=[k for k in by_section if k]).values_list('id', 'name'))

        result = []
        for section_id, rows in by_section.items():
            c = attendance_modes.count_statuses(rows)
            total = len(rows)
            present_and_late = c['present'] + c['late']
            percentage = (present_and_late / total * 100) if total > 0 else 0

            result.append({
                'class_id': str(section_id),
                'class_name': section_names.get(section_id),
                'total_records': total,
                'present': c['present'],
                'absent': c['absent'],
                'late': c['late'],
                'excused': c['excused'],
                'attendance_percentage': round(percentage, 2)
            })

        # Sort by attendance percentage
        result.sort(key=lambda x: x['attendance_percentage'], reverse=True)

        return Response({
            'period': {'from': date_from, 'to': date_to},
            'classes': result
        })

    @action(detail=False, methods=['get'], url_path='analytics/student/(?P<student_id>[^/.]+)')
    def analytics_student(self, request, student_id=None):
        """Get individual student attendance report"""
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')

        try:
            student = scope_by_organization(Student.objects.all(), request).get(id=student_id)
        except (Student.DoesNotExist, ValueError, ValidationError):
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        queryset = self.get_queryset().filter(student_id=student_id)
        if date_from and date_to:
            queryset = queryset.filter(date__range=[date_from, date_to])

        # Status counts (one derived status per day)
        recs = attendance_modes.day_records(queryset, getattr(request, 'organization', None))
        status_map = dict(attendance_modes.count_statuses(recs))

        total = len(recs)
        present = status_map.get('present', 0)
        absent = status_map.get('absent', 0)
        late = status_map.get('late', 0)
        excused = status_map.get('excused', 0)
        attendance_percentage = ((present + late) / total * 100) if total > 0 else 0

        # Get threshold
        settings = _attendance_settings(request)
        threshold = float(settings.low_attendance_threshold) if settings else 75.0

        # Monthly breakdown
        months = defaultdict(list)
        for r in recs:
            months[r['date'].strftime('%Y-%m')].append(r)
        monthly_breakdown = []
        for month in sorted(months):
            c = attendance_modes.count_statuses(months[month])
            m_total = len(months[month])
            m_present = c['present'] + c['late']
            m_percentage = (m_present / m_total * 100) if m_total > 0 else 0
            monthly_breakdown.append({
                'month': month,
                'total': m_total,
                'present': c['present'],
                'late': c['late'],
                'absent': c['absent'],
                'excused': c['excused'],
                'percentage': round(m_percentage, 2)
            })

        return Response({
            'student_id': str(student.id),
            'student_name': f"{student.first_name} {student.last_name}",
            'roll_number': student.roll_number,
            'section_name': student.current_section.full_name if student.current_section else '',
            'period': {
                'from': date_from or 'all',
                'to': date_to or 'all'
            },
            'mode': attendance_modes.get_mode(getattr(request, 'organization', None)),
            'total_days': total,
            'present_days': present,
            'absent_days': absent,
            'late_days': late,
            'excused_days': excused,
            'partial_days': status_map.get('partial', 0),
            'attendance_percentage': round(attendance_percentage, 2),
            'threshold': threshold,
            'is_below_threshold': attendance_percentage < threshold,
            'monthly_breakdown': monthly_breakdown
        })

    @action(detail=False, methods=['get'], url_path='analytics/low-attendance')
    def analytics_low_attendance(self, request):
        """Get students with attendance below threshold"""
        class_id = request.query_params.get('class_id')
        threshold = request.query_params.get('threshold')
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')

        # Get threshold from settings if not provided
        if not threshold:
            settings = _attendance_settings(request)
            threshold = float(settings.low_attendance_threshold) if settings else 75.0
        else:
            threshold = float(threshold)

        # Default date range to current academic year or last 30 days
        if not date_from or not date_to:
            today = timezone.localdate()
            date_to = today.isoformat()
            date_from = (today - timedelta(days=30)).isoformat()

        # Get all students
        students_queryset = scope_by_organization(Student.objects.all(), request).filter(status='active')
        if class_id:
            students_queryset = students_queryset.filter(current_section_id=class_id)

        low_attendance_students = []
        students_queryset = students_queryset.select_related('current_section')
        per_student = defaultdict(list)
        for r in attendance_modes.day_records(
                Attendance.objects.filter(student__in=students_queryset, date__range=[date_from, date_to]),
                getattr(request, 'organization', None)):
            per_student[r['student_id']].append(r)
        for student in students_queryset:
            days = per_student.get(student.id)
            if not days:
                continue
            total = len(days)
            present = sum(1 for d in days if attendance_modes.is_present(d))
            absent = sum(1 for d in days if d['status'] == 'absent')
            percentage = (present / total * 100)

            if percentage < threshold:
                low_attendance_students.append({
                    'student_id': str(student.id),
                    'student_name': f"{student.first_name} {student.last_name}",
                    'roll_number': student.roll_number,
                    'section_name': student.current_section.full_name if student.current_section else '',
                    'attendance_percentage': round(percentage, 2),
                    'absent_days': absent,
                    'total_days': total,
                    'threshold': threshold
                })

        # Sort by attendance percentage (lowest first)
        low_attendance_students.sort(key=lambda x: x['attendance_percentage'])

        return Response({
            'period': {'from': date_from, 'to': date_to},
            'threshold': threshold,
            'count': len(low_attendance_students),
            'students': low_attendance_students
        })

    @action(detail=False, methods=['get'], url_path='analytics/export')
    def export(self, request):
        """Export attendance data as CSV"""
        format_type = request.query_params.get('format', 'csv')
        class_id = request.query_params.get('class_id')
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')
        student_id = request.query_params.get('student_id')

        queryset = self.get_queryset()
        if class_id:
            queryset = queryset.filter(section_id=class_id)
        if date_from and date_to:
            queryset = queryset.filter(date__range=[date_from, date_to])
        if student_id:
            queryset = queryset.filter(student_id=student_id)

        if format_type == 'csv':
            response = HttpResponse(content_type='text/csv')
            response['Content-Disposition'] = f'attachment; filename="attendance_export_{timezone.localdate().strftime("%Y%m%d")}.csv"'

            writer = csv.writer(response)
            writer.writerow(['Date', 'Student Name', 'Roll No', 'Class', 'Session', 'Status', 'Remarks', 'Marked By', 'Period'])

            for attendance in queryset:
                writer.writerow([safe_cell(c) for c in (
                    attendance.date.isoformat(),
                    f"{attendance.student.first_name} {attendance.student.last_name}",
                    attendance.student.roll_number,
                    attendance.section.name,
                    attendance.session.name if attendance.session else '',
                    attendance.status,
                    attendance.remarks,
                    attendance.marked_by.full_name if attendance.marked_by else '',
                    attendance.period.name if attendance.period_id else ''
                )])

            return response

        return Response({'error': 'Unsupported format'}, status=status.HTTP_400_BAD_REQUEST)


# =============================================================================
# GRADES / EXAM VIEWSETS
# =============================================================================

class ExamTypeViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for ExamType management"""
    queryset = ExamType.objects.all()
    serializer_class = ExamTypeSerializer
    permission_classes = [IsAdminOrStaff]

    def get_queryset(self):
        queryset = scope_by_organization(ExamType.objects.all(), self.request)
        is_active = self.request.query_params.get('is_active', None)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('display_order', 'name')


class GradingScaleViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for GradingScale management"""
    queryset = GradingScale.objects.all()
    serializer_class = GradingScaleSerializer
    permission_classes = [IsAdminOrStaff]

    def get_queryset(self):
        queryset = scope_by_organization(GradingScale.objects.prefetch_related('ranges').all(), self.request)
        is_active = self.request.query_params.get('is_active', None)
        is_default = self.request.query_params.get('is_default', None)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        if is_default is not None:
            queryset = queryset.filter(is_default=is_default.lower() == 'true')

        return queryset.order_by('-is_default', 'name')

    @action(detail=True, methods=['post'], url_path='add-range')
    def add_range(self, request, pk=None):
        """Add a grade range to a grading scale"""
        grading_scale = self.get_object()
        serializer = GradeRangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        grade_range = serializer.save(grading_scale=grading_scale)
        return Response(GradeRangeSerializer(grade_range).data, status=status.HTTP_201_CREATED)


class ExamViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for Exam management"""
    permission_classes = [IsAdminOrStaff]

    def get_serializer_class(self):
        if self.action == 'create':
            return ExamCreateSerializer
        elif self.action == 'retrieve':
            return ExamDetailSerializer
        return ExamListSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def get_queryset(self):
        queryset = Exam.objects.select_related(
            'exam_type', 'academic_year', 'section', 'subject'
        ).all()
        queryset = scope_by_organization(queryset, self.request, 'academic_year__organization')

        # Apply filters
        exam_type = self.request.query_params.get('exam_type')
        academic_year = self.request.query_params.get('academic_year')
        class_id = self.request.query_params.get('class')
        subject = self.request.query_params.get('subject')
        is_published = self.request.query_params.get('is_published')
        is_locked = self.request.query_params.get('is_locked')
        is_active = self.request.query_params.get('is_active')
        teacher = self.request.query_params.get('teacher')

        if exam_type:
            queryset = queryset.filter(exam_type_id=exam_type)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)
        if class_id:
            queryset = queryset.filter(section_id=class_id)
        if subject:
            queryset = queryset.filter(subject_id=subject)
        if is_published is not None:
            queryset = queryset.filter(is_published=is_published.lower() == 'true')
        if is_locked is not None:
            queryset = queryset.filter(is_locked=is_locked.lower() == 'true')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        if teacher:
            # Filter by teacher's courses
            queryset = queryset.filter(
                section__courses__teacher_id=teacher,
                subject__courses__teacher_id=teacher
            ).distinct()

        return queryset.order_by('-academic_year__start_date', 'exam_type__display_order')

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """
        Publish exam results.

        POST /academics/exams/{id}/publish/

        Marks the exam as published and optionally triggers parent notifications.
        """
        exam = self.get_object()
        exam.is_published = True
        exam.save()
        from .results_sync import sync_exam_results
        sync_exam_results(exam)          # the per-student results parents and students read

        notifications_sent = 0
        notify = request.data.get('notify_parents')
        if notify is True or str(notify).lower() == 'true':
            notifications_sent = self._notify_parents(exam)

        return Response({
            'message': 'Exam results published successfully',
            'exam_id': str(exam.id),
            'exam_name': exam.name,
            'is_published': True,
            'notifications_sent': notifications_sent,
        })

    @staticmethod
    def _notify_parents(exam):
        """In-app notification to the parents of the exam's students (same school only)."""
        from notifications.models import Notification
        from notifications.targets import parent_user_ids_of_students
        students = Student.objects.filter(organization=exam.academic_year.organization, status='active')
        if exam.section_id:
            students = students.filter(current_section_id=exam.section_id)
        elif exam.grade_id:
            students = students.filter(current_section__grade_id=exam.grade_id)
        else:
            return 0
        from notifications.hub.publishers import publish_exam_results
        hub = publish_exam_results(exam.academic_year.organization, students, exam.name, f'exam:{exam.pk}')
        if hub is not None:          # the school is on the notification hub: it owns the parents' notices
            return hub['events']
        user_ids = parent_user_ids_of_students(students)
        Notification.objects.bulk_create([
            Notification(
                user_id=uid, title='Exam results published',
                body=f'Results for {exam.name} are now available.', channel='in_app',
                event_type='exam_results_published', related_model='academics.Exam',
                related_object_id=exam.id, status='sent',
            ) for uid in user_ids
        ])
        try:  # push to the same parents; a push failure never breaks publishing
            from notifications.push import send_push
            send_push(user_ids, 'Exam results published', f'Results for {exam.name} are now available.',
                      {'event_type': 'exam_results_published', 'related_model': 'academics.Exam',
                       'related_object_id': exam.id},
                      organization=exam.academic_year.organization)
        except Exception:
            pass
        return len(user_ids)

    @action(detail=False, methods=['post'], url_path='bulk_publish')
    def bulk_publish(self, request):
        """
        Bulk publish exams by section.

        POST /academics/exams/bulk_publish/

        Request body:
        {
            "section_id": "uuid",
            "exam_type_id": "uuid",  # optional
            "academic_year_id": "uuid"  # optional
        }

        Publishes all exams for the specified section.
        Optionally filter by exam_type and academic_year.
        """
        section_id = request.data.get('section_id')
        exam_type_id = request.data.get('exam_type_id')
        academic_year_id = request.data.get('academic_year_id')

        if not section_id:
            return Response(
                {'error': 'section_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _scoped_section(request, section_id)
        if section is None:
            return Response(
                {'error': 'Section not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Build query: this section's exams plus grade-level exams (no section) of its grade
        query = (Q(section=section) | Q(section__isnull=True, grade_id=section.grade_id)) & Q(is_active=True)
        query &= Q(academic_year__organization=section.academic_year.organization)

        if exam_type_id:
            query &= Q(exam_type_id=exam_type_id)

        if academic_year_id:
            query &= Q(academic_year_id=academic_year_id)
        else:
            # Default to current academic year
            current_year = AcademicYear.all_objects.filter(
                organization_id=section.academic_year.organization_id, is_current=True
            ).first()
            if current_year:
                query &= Q(academic_year=current_year)

        # Publish exams
        exams = Exam.objects.filter(query)
        if exam_type_id and not scope_by_organization(
                ExamType.objects.filter(id=exam_type_id), request).exists():
            return Response({'error': 'Exam type not found'}, status=status.HTTP_404_NOT_FOUND)
        to_sync = list(exams.select_related('exam_type', 'academic_year', 'section', 'grade'))
        count = exams.update(is_published=True)
        from .results_sync import sync_exam_results
        done = set()
        for exam in to_sync:                 # one pass per exam type and section is enough
            key = (exam.exam_type_id, exam.academic_year_id, exam.section_id or exam.grade_id)
            if key not in done:
                done.add(key)
                sync_exam_results(exam)

        # Get list of published exams
        published_exams = list(exams.values('id', 'name', 'exam_type__name', 'subject__name'))

        # Trigger bulk parent notifications
        from notifications.push import notify_and_push
        from .models import StudentEnrollment, Parent

        # Find all current students in this section
        student_ids = StudentEnrollment.objects.filter(
            section=section,
            is_current=True
        ).values_list('student_id', flat=True)

        from notifications.hub.publishers import publish_exam_results
        import hashlib
        key = 'bulk:' + hashlib.sha1(','.join(sorted(str(e['id']) for e in published_exams)).encode()).hexdigest()[:20]
        names = ', '.join(e['name'] for e in published_exams[:3]) or 'exams'
        hub = publish_exam_results(
            section.academic_year.organization, Student.objects.filter(pk__in=list(student_ids)), names, key) \
            if (student_ids and published_exams) else None
        if student_ids and hub is None:
            # Find unique parents of these students
            parent_user_ids = Parent.objects.filter(
                students__id__in=student_ids,
                is_active=True,
                user_profile__user__isnull=False
            ).values_list('user_profile__user_id', flat=True).distinct()

            if parent_user_ids:
                exam_names = ", ".join([e['name'] for e in published_exams[:3]])
                if len(published_exams) > 3:
                    exam_names += f" and {len(published_exams) - 3} more"

                title = "Exam Results Published"
                body = f"Results for {exam_names} have been published for {section.full_name}."

                notify_and_push(
                    user_ids=list(parent_user_ids),
                    organization=section.academic_year.organization,
                    title=title,
                    body=body,
                    event_type='exam_published',
                    related_model='academics.Section',
                    related_object_id=str(section.id)
                )

        return Response({
            'message': f'Successfully published {count} exams for section {section.full_name}',
            'section': {
                'id': str(section.id),
                'name': section.full_name
            },
            'count': count,
            'exams': published_exams
        })

    @action(detail=True, methods=['post'])
    def lock(self, request, pk=None):
        """Lock exam to prevent further edits"""
        exam = self.get_object()
        exam.is_locked = True
        exam.save()
        return Response({
            'message': 'Exam locked successfully',
            'exam_id': str(exam.id),
            'is_locked': True
        })

    @action(detail=True, methods=['post'])
    def unlock(self, request, pk=None):
        """Unlock exam to allow edits"""
        exam = self.get_object()
        exam.is_locked = False
        exam.save()
        return Response({
            'message': 'Exam unlocked successfully',
            'exam_id': str(exam.id),
            'is_locked': False
        })

    @action(detail=False, methods=['get'], url_path='my-exams')
    def my_exams(self, request):
        """Get exams for the logged-in staff member's courses"""
        if not hasattr(request.user, 'profile'):
            return Response({'error': 'User profile not found'}, status=status.HTTP_404_NOT_FOUND)

        teacher_id = request.user.profile.id
        courses = Course.objects.filter(teacher_id=teacher_id, is_active=True)

        # Get class-subject pairs from courses
        class_subject_pairs = [(c.section_id, c.subject_id) for c in courses]

        if not class_subject_pairs:
            return Response([])

        # Build query for matching exams
        query = Q()
        for section_id, subject_id in class_subject_pairs:
            query |= Q(section_id=section_id, subject_id=subject_id)

        exams = self.get_queryset().filter(query)
        serializer = ExamListSerializer(exams, many=True)
        return Response(serializer.data)


def _overall_grade(request, percentage):
    """Grade label for an overall percentage, from the school's default grading scale."""
    organization = getattr(request, 'organization', None)
    scale = GradingScale.all_objects.filter(
        organization=organization, is_default=True, is_active=True,
    ).first() if organization is not None else None
    if scale is not None:
        rng = scale.ranges.filter(min_percentage__lte=percentage, max_percentage__gte=percentage).first()
        return rng.grade if rng else None
    for floor, label in ((90, 'A+'), (80, 'A'), (70, 'B+'), (60, 'B'), (50, 'C'), (40, 'D')):
        if percentage >= floor:
            return label
    return 'F'


class StudentMarkViewSet(SoftDeleteActionsMixin, TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """ViewSet for StudentMark management. DELETE is a soft delete; POST <id>/restore/ undoes it (admin)."""
    permission_classes = [IsAdminOrStaff]
    soft_delete_label = 'student_mark'

    def get_permissions(self):
        if self.action == 'my_children_results':
            self.permission_classes = [IsParent]
        else:
            self.permission_classes = [IsSchoolAdmin] if self.action == 'restore' else [IsAdminOrStaff]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return StudentMarkCreateUpdateSerializer
        return StudentMarkSerializer

    def get_queryset(self):
        mode = deleted_mode(self.request, self.action)
        queryset = (StudentMark.all_objects if mode else StudentMark.objects).select_related(
            'exam', 'exam__exam_type', 'exam__section', 'exam__subject',
            'student', 'entered_by'
        ).all()
        queryset = scope_by_organization(queryset, self.request, 'student__organization')
        if mode == 'only':
            queryset = queryset.filter(deleted_at__isnull=False)

        exam = self.request.query_params.get('exam')
        student = self.request.query_params.get('student')
        class_id = self.request.query_params.get('class')

        if exam:
            queryset = queryset.filter(exam_id=exam)
        if student:
            queryset = queryset.filter(student_id=student)
        if class_id:
            queryset = queryset.filter(exam__section_id=class_id)

        return queryset.order_by('student__roll_number')

    @action(detail=False, methods=['post'])
    def bulk(self, request):
        """Bulk create/update marks for an exam"""
        serializer = BulkMarksSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        exam_id = serializer.validated_data['exam_id']
        marks_data = serializer.validated_data['marks']

        exam = _scoped_exam(request, exam_id)
        if exam is None:
            return Response({'error': 'Exam not found'}, status=status.HTTP_404_NOT_FOUND)

        if exam.is_locked:
            return Response({'error': 'This exam is locked and marks cannot be edited.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if exam.is_published:
            return Response({'error': 'This exam is published and marks cannot be edited.'},
                            status=status.HTTP_400_BAD_REQUEST)

        # Every student must belong to this school
        student_ids = {str(m['student_id']) for m in marks_data}
        valid_ids = {
            str(i) for i in scope_by_organization(Student.objects.filter(id__in=student_ids), request)
            .values_list('id', flat=True)
        }
        if student_ids - valid_ids:
            return Response({'error': 'Student not found', 'student_ids': sorted(student_ids - valid_ids)},
                            status=status.HTTP_404_NOT_FOUND)

        entered_by = request.user.profile if hasattr(request.user, 'profile') else None
        created_count = 0
        updated_count = 0

        with transaction.atomic():
            for mark_entry in marks_data:
                student_id = mark_entry['student_id']
                marks_obtained = mark_entry.get('marks_obtained')
                is_absent = mark_entry.get('is_absent', False)
                remarks = mark_entry.get('remarks', '')
                status_val = mark_entry.get('status', 'draft')  # FR80: draft/submitted

                # Validate marks (FR79)
                if not is_absent and marks_obtained is not None:
                    if marks_obtained < 0 or marks_obtained > exam.max_marks:
                        continue  # Skip invalid marks

                # Prepare defaults
                defaults = {
                    'marks_obtained': marks_obtained if not is_absent else None,
                    'is_absent': is_absent,
                    'remarks': remarks,
                    'entered_by': entered_by,
                    'status': status_val,
                }

                # Add submitted_at timestamp if status is submitted
                if status_val == 'submitted':
                    from django.utils import timezone
                    defaults['submitted_at'] = timezone.now()

                # A soft-deleted mark for this exam/student is brought back by re-entering it
                StudentMark.all_objects.filter(
                    exam=exam, student_id=student_id, deleted_at__isnull=False,
                ).update(deleted_at=None, deleted_by=None)
                previous = StudentMark.objects.filter(exam=exam, student_id=student_id).first()
                old_marks = previous.marks_obtained if previous else None
                old_grade = previous.grade if previous else ''

                mark, created = StudentMark.objects.update_or_create(
                    exam=exam,
                    student_id=student_id,
                    defaults=defaults
                )

                if previous is not None and old_marks != mark.marks_obtained:
                    MarkAuditLog.objects.create(
                        student_mark=mark, old_marks=old_marks, new_marks=mark.marks_obtained,
                        old_grade=old_grade, new_grade=mark.grade, changed_by=entered_by,
                    )

                if created:
                    created_count += 1
                else:
                    updated_count += 1

        return Response({
            'message': 'Marks saved successfully',
            'created': created_count,
            'updated': updated_count
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='my-children-results')
    def my_children_results(self, request):
        """
        Parent portal: one summary row per linked child, built only from PUBLISHED exams.

        GET /api/academics/student-marks/my-children-results/?academic_year_id=<uuid>
        Children are the parent's own active, portal-enabled, not end-dated links in this school.
        """
        import uuid as _uuid
        children = list(parent_children_for_request(request, request.user)
                        .select_related('current_section__grade').order_by('first_name', 'last_name'))
        year_id = request.query_params.get('academic_year_id')
        marks = StudentMark.objects.filter(
            student_id__in=[c.id for c in children], exam__is_published=True,
        ).select_related('exam')
        if year_id:
            try:
                _uuid.UUID(str(year_id))
            except ValueError:
                return Response({'error': 'academic_year_id is invalid'}, status=status.HTTP_400_BAD_REQUEST)
            marks = marks.filter(exam__academic_year_id=year_id)

        per_child = defaultdict(list)
        for m in marks:
            per_child[m.student_id].append(m)

        data = []
        for child in children:
            child_marks = per_child.get(child.id, [])
            scored = [m for m in child_marks if m.percentage is not None]
            overall = (sum(float(m.percentage) for m in scored) / len(scored)) if scored else 0.0
            dates = [m.exam.exam_date for m in child_marks if m.exam.exam_date]
            grade = _overall_grade(request, overall) if scored else None
            data.append({
                'student_id': str(child.id),
                'student_name': f"{child.first_name} {child.last_name}".strip(),
                'roll_number': child.roll_number or '',
                'class_name': child.current_section.full_name if child.current_section else '',
                'overall_percentage': round(overall, 2),
                'overall_grade': grade,
                'latest_exam_date': max(dates).isoformat() if dates else None,
                'total_exams': len(child_marks),
                'completed_exams': len(scored),
            })
        return Response(data)

    @action(detail=False, methods=['get'], url_path='by-exam')
    def by_exam(self, request):
        """Get all marks for an exam with student list"""
        exam_id = request.query_params.get('exam_id')
        if not exam_id:
            return Response({'error': 'exam_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        exam = _scoped_exam(request, exam_id)
        if exam is None:
            return Response({'error': 'Exam not found'}, status=status.HTTP_404_NOT_FOUND)

        # Students of the section, or of the whole grade for a grade-level exam
        students = scope_by_organization(Student.objects.all(), request)
        if exam.section_id:
            students = students.filter(current_section=exam.section, status='active')
        else:
            students = students.filter(current_section__grade_id=exam.grade_id, status='active')
        students = students.order_by('roll_number', 'first_name')

        # Get existing marks
        marks = StudentMark.objects.filter(exam=exam)
        marks_map = {str(m.student_id): m for m in marks}

        result = []
        for student in students:
            mark = marks_map.get(str(student.id))
            result.append({
                'student_id': str(student.id),
                'student_name': f"{student.first_name} {student.last_name}",
                'roll_number': student.roll_number,
                'marks_obtained': float(mark.marks_obtained) if mark and mark.marks_obtained is not None else None,
                'is_absent': mark.is_absent if mark else False,
                'percentage': float(mark.percentage) if mark and mark.percentage is not None else None,
                'grade': mark.grade if mark else '',
                'remarks': mark.remarks if mark else '',
                'mark_id': str(mark.id) if mark else None
            })

        # Calculate stats
        valid_marks = [r['marks_obtained'] for r in result if r['marks_obtained'] is not None]
        stats = {
            'total_students': len(result),
            'marks_entered': len(valid_marks),
            'pending': len(result) - len(valid_marks),
            'average': round(sum(valid_marks) / len(valid_marks), 2) if valid_marks else 0,
            'highest': max(valid_marks) if valid_marks else 0,
            'lowest': min(valid_marks) if valid_marks else 0
        }

        return Response({
            'exam_id': str(exam.id),
            'exam_name': exam.name,
            'section_name': exam.section.full_name if exam.section_id else (exam.grade.name if exam.grade_id else ''),
            'subject_name': exam.subject.name,
            'max_marks': float(exam.max_marks),
            'passing_marks': float(exam.passing_marks) if exam.passing_marks else None,
            'stats': stats,
            'students': result
        })

    @action(detail=False, methods=['get'], url_path='analytics/class-performance')
    def class_performance(self, request):
        """Get class performance analytics"""
        class_id = request.query_params.get('class_id')
        academic_year = request.query_params.get('academic_year')
        subject = request.query_params.get('subject')
        exam_type = request.query_params.get('exam_type')

        if not class_id:
            return Response({'error': 'class_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        # Get exams for the class
        exams = scope_by_organization(
            Exam.objects.filter(section_id=class_id, is_active=True), request, 'academic_year__organization')
        if academic_year:
            exams = exams.filter(academic_year_id=academic_year)
        if subject:
            exams = exams.filter(subject_id=subject)
        if exam_type:
            exams = exams.filter(exam_type_id=exam_type)

        # Get all marks for these exams
        marks = StudentMark.objects.filter(
            exam__in=exams,
            marks_obtained__isnull=False
        )

        if not marks.exists():
            return Response({
                'message': 'No marks found',
                'class_id': class_id,
                'total_students': 0,
                'average': 0,
                'highest': 0,
                'lowest': 0,
                'pass_percentage': 0,
                'grade_distribution': []
            })

        # Calculate stats
        stats = marks.aggregate(
            average=Avg('percentage'),
            highest=Max('percentage'),
            lowest=Min('percentage'),
            total=Count('id')
        )

        # Calculate pass percentage
        pass_count = marks.filter(percentage__gte=40).count()  # 40% as default pass mark
        pass_percentage = (pass_count / stats['total'] * 100) if stats['total'] > 0 else 0

        # Grade distribution
        grade_counts = marks.values('grade').annotate(count=Count('grade'))
        grade_distribution = [
            {'grade': g['grade'] or 'Ungraded', 'count': g['count']}
            for g in grade_counts
        ]

        section_obj = _scoped_section(request, class_id)
        section_name = section_obj.full_name if section_obj else ''

        return Response({
            'section_id': class_id,
            'section_name': section_name,
            'total_students': marks.values('student').distinct().count(),
            'students_appeared': stats['total'],
            'average': round(stats['average'] or 0, 2),
            'highest': round(stats['highest'] or 0, 2),
            'lowest': round(stats['lowest'] or 0, 2),
            'pass_percentage': round(pass_percentage, 2),
            'grade_distribution': grade_distribution
        })

    @action(detail=False, methods=['get'], url_path='analytics/subject-comparison')
    def subject_comparison(self, request):
        """Get subject-wise comparison"""
        class_id = request.query_params.get('class_id')
        academic_year = request.query_params.get('academic_year')
        exam_type = request.query_params.get('exam_type')

        if not class_id:
            return Response({'error': 'class_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        exams = scope_by_organization(
            Exam.objects.filter(section_id=class_id, is_active=True), request, 'academic_year__organization')
        if academic_year:
            exams = exams.filter(academic_year_id=academic_year)
        if exam_type:
            exams = exams.filter(exam_type_id=exam_type)

        # Group by subject
        result = []
        subjects = Subject.objects.filter(exams__in=exams).distinct()

        for subject in subjects:
            subject_marks = StudentMark.objects.filter(
                exam__in=exams.filter(subject=subject),
                marks_obtained__isnull=False
            )

            if subject_marks.exists():
                stats = subject_marks.aggregate(
                    average=Avg('percentage'),
                    highest=Max('percentage'),
                    lowest=Min('percentage'),
                    count=Count('id')
                )

                result.append({
                    'subject_id': str(subject.id),
                    'subject_name': subject.name,
                    'average': round(stats['average'] or 0, 2),
                    'highest': round(stats['highest'] or 0, 2),
                    'lowest': round(stats['lowest'] or 0, 2),
                    'students_count': stats['count']
                })

        # Sort by average (descending)
        result.sort(key=lambda x: x['average'], reverse=True)

        return Response({
            'class_id': class_id,
            'subjects': result
        })

    @action(detail=False, methods=['get'], url_path='analytics/student-progress/(?P<student_id>[^/.]+)')
    def student_progress(self, request, student_id=None):
        """Get student progress over exams"""
        academic_year = request.query_params.get('academic_year')
        subject = request.query_params.get('subject')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            student = scope_by_organization(Student.objects.all(), request).get(id=student_id)
        except (Student.DoesNotExist, DjangoValidationError, ValueError):
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        marks = StudentMark.objects.filter(student=student).select_related(
            'exam', 'exam__exam_type', 'exam__subject'
        )

        if academic_year:
            marks = marks.filter(exam__academic_year_id=academic_year)
        if subject:
            marks = marks.filter(exam__subject_id=subject)

        marks = marks.order_by('exam__exam_type__display_order', 'exam__exam_date')

        exams_data = []
        for mark in marks:
            exams_data.append({
                'exam_id': str(mark.exam.id),
                'exam_name': mark.exam.name,
                'exam_type': mark.exam.exam_type.name,
                'subject': mark.exam.subject.name,
                'date': mark.exam.exam_date.isoformat() if mark.exam.exam_date else None,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained is not None else None,
                'max_marks': float(mark.exam.max_marks),
                'percentage': float(mark.percentage) if mark.percentage is not None else None,
                'grade': mark.grade,
                'is_absent': mark.is_absent
            })

        return Response({
            'student_id': str(student.id),
            'student_name': f"{student.first_name} {student.last_name}",
            'section_name': student.current_section.full_name if student.current_section else '',
            'exams': exams_data
        })

    @action(detail=False, methods=['get'], url_path='analytics/grade-distribution')
    def grade_distribution(self, request):
        """Get grade distribution for an exam or class"""
        exam_id = request.query_params.get('exam_id')
        class_id = request.query_params.get('class_id')
        academic_year = request.query_params.get('academic_year')

        marks = scope_by_organization(
            StudentMark.objects.filter(marks_obtained__isnull=False), request, 'student__organization')

        if exam_id:
            marks = marks.filter(exam_id=exam_id)
        elif class_id:
            marks = marks.filter(exam__section_id=class_id)
            if academic_year:
                marks = marks.filter(exam__academic_year_id=academic_year)

        if not marks.exists():
            return Response({'grades': []})

        total = marks.count()
        grade_counts = marks.values('grade').annotate(count=Count('grade')).order_by('-count')

        distribution = []
        for g in grade_counts:
            distribution.append({
                'grade': g['grade'] or 'Ungraded',
                'count': g['count'],
                'percentage': round(g['count'] / total * 100, 2)
            })

        return Response({
            'total_students': total,
            'grades': distribution
        })


class MarkAuditLogViewSet(TenantScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """ViewSet for viewing mark audit logs"""
    queryset = MarkAuditLog.objects.all()
    serializer_class = MarkAuditLogSerializer
    permission_classes = [IsAdminOrStaff]

    def get_queryset(self):
        queryset = MarkAuditLog.objects.select_related(
            'student_mark', 'student_mark__student', 'student_mark__exam', 'changed_by'
        ).all()
        queryset = scope_by_organization(queryset, self.request, 'student_mark__student__organization')

        student_mark = self.request.query_params.get('student_mark')
        student = self.request.query_params.get('student')
        exam = self.request.query_params.get('exam')

        if student_mark:
            queryset = queryset.filter(student_mark_id=student_mark)
        if student:
            queryset = queryset.filter(student_mark__student_id=student)
        if exam:
            queryset = queryset.filter(student_mark__exam_id=exam)

        return queryset.order_by('-created_at')


# =============================================================================
# STUDENT ADMISSION WITH PARENT LINKING
# =============================================================================

class StudentAdmissionViewSet(viewsets.ViewSet):
    """
    ViewSet for student admission workflow.

    Creates student with auto-generated credentials and optionally creates
    parent accounts with auto-generated credentials as well.

    POST /api/academics/admissions/
    - Creates student, user account, and profile
    - Creates parent accounts with auto-generated credentials
    - Links parents to student via StudentParent junction
    - Returns all generated credentials for SMS notification
    """
    permission_classes = [IsStaffAdminOrClerk, IsSameTenant]

    def finalize_response(self, request, response, *args, **kwargs):
        from .field_perms import strip_medical_from_response
        response = super().finalize_response(request, response, *args, **kwargs)
        if getattr(response, 'data', None) is not None and request.user.is_authenticated:
            strip_medical_from_response(response, request.user)
        return response

    def create(self, request):
        """
        Process student admission with parent account creation.

        Request body:
        {
            "first_name": "Student First",
            "last_name": "Student Last",
            "date_of_birth": "2010-01-15",
            "gender": "male",
            "admission_number": "2024001",
            "admission_date": "2024-04-01",
            "current_section": "<section-uuid>",
            "academic_year": "<academic-year-uuid>",  // optional
            "roll_number": "01",  // optional
            "address_line1": "123 Main St",
            "city": "Korba",
            "state": "Chhattisgarh",
            "postal_code": "495677",
            "parents": [
                {
                    "first_name": "Parent First",
                    "last_name": "Parent Last",
                    "relation": "father",
                    "phone": "9876543210",
                    "email": "parent@email.com",
                    "occupation": "Engineer",
                    "is_primary_contact": true
                }
            ],
            "create_parent_accounts": true
        }

        Response (201):
        {
            "id": "<student-uuid>",
            "admission_number": "2024001",
            "full_name": "Student First Student Last",
            "student_credentials": {
                "username": "student_2024001",
                "password": "Abc12345",
                "must_change_password": true
            },
            "parent_credentials": [
                {
                    "parent_id": "<parent-uuid>",
                    "name": "Parent First Parent Last",
                    "relation": "father",
                    "phone": "9876543210",
                    "username": "parent_9876543210",
                    "password": "Xyz98765",
                    "existing_account": false
                }
            ]
        }
        """
        serializer = StudentAdmissionSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        from .duplicates import duplicate_conflict
        conflict = duplicate_conflict(request, require_organization(request), serializer.validated_data)
        if conflict is not None:
            return conflict
        student = serializer.save(organization=require_organization(request))

        response_serializer = StudentAdmissionResponseSerializer(student)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


# =============================================================================
# PHASE A: ACADEMIC STRUCTURE VIEWSETS
# =============================================================================

class SchoolSettingsViewSet(TenantScopedViewSetMixin, viewsets.ViewSet):
    """
    ViewSet for SchoolSettings management (one instance per organization).

    Endpoints:
    - GET /settings/ - Retrieve current org's settings
    - PATCH /settings/ - Update settings (admin only)

    No list, create, or delete operations.
    """
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        self.permission_classes = [IsSchoolAdmin] if self.action in ('update', 'partial_update') else [IsAuthenticated]
        return super().get_permissions()

    def list(self, request):
        """
        Get the current organization's school settings, creating it if it
        doesn't exist yet.
        """
        from .models import SchoolSettings
        from .serializers import SchoolSettingsSerializer

        settings, created = SchoolSettings.all_objects.get_or_create(
            organization=require_organization(request),
            defaults={
                'admission_number_prefix': 'SVP',
            }
        )

        serializer = SchoolSettingsSerializer(settings, context={'request': request})
        return Response(serializer.data)

    def partial_update(self, request, pk=None):
        """
        Update the current organization's school settings (admin only).

        Requires admin/staff permissions.
        """
        from .models import SchoolSettings
        from .serializers import SchoolSettingsSerializer

        settings, created = SchoolSettings.all_objects.get_or_create(
            organization=require_organization(request))
        serializer = SchoolSettingsSerializer(
            settings,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(serializer.data)


class AcademicYearViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for AcademicYear management with enhanced features.

    Provides full CRUD operations plus custom actions:
    - set_current: Mark this academic year as the current one

    Filters:
    - status: Filter by status (planning/active/completed)
    - is_current: Filter current academic year

    Default ordering: start_date descending (newest first)
    """
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering_fields = ['start_date', 'end_date', 'name']

    def get_queryset(self):
        """
        Get academic years with filtering support.

        Query params:
        - status: planning/active/completed
        - is_current: true/false
        """
        from .models import AcademicYear

        queryset = scope_by_organization(AcademicYear.objects.all(), self.request)

        # Apply filters
        status_filter = self.request.query_params.get('status', None)
        is_current = self.request.query_params.get('is_current', None)

        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if is_current is not None:
            queryset = queryset.filter(is_current=is_current.lower() == 'true')

        return queryset.order_by('-start_date')

    def get_serializer_class(self):
        from .serializers import AcademicYearSerializer
        return AcademicYearSerializer

    def get_permissions(self):
        """
        Admin only for create/update/delete, authenticated for read.
        """
        writes = ['create', 'update', 'partial_update', 'destroy', 'set_current']
        self.permission_classes = [IsSchoolAdmin] if self.action in writes else [IsAuthenticated]
        return super().get_permissions()

    @action(detail=False, methods=['get'])
    def current(self, request):
        """Get or create the current academic year"""
        academic_year = get_current_academic_year(require_organization(request))
        serializer = self.get_serializer_class()(academic_year)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='set-current')
    def set_current(self, request, pk=None):
        """
        Set this academic year as the current one.

        Unsets is_current on all other academic years.
        Requires admin permissions.
        """
        from .models import AcademicYear

        academic_year = self.get_object()

        with transaction.atomic():
            # Unset all other academic years of this school
            AcademicYear.all_objects.filter(
                organization_id=academic_year.organization_id, is_current=True
            ).update(is_current=False)

            # Set this one as current
            academic_year.is_current = True
            academic_year.save()

        from .serializers import AcademicYearSerializer
        serializer = AcademicYearSerializer(academic_year)
        return Response({
            'message': f'Academic year {academic_year.name} set as current',
            'academic_year': serializer.data
        })


class GradeViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for Grade management.

    Provides full CRUD operations plus custom actions:
    - clone: Clone grade structure to a new academic year

    Filters:
    - academic_year: Filter by academic year ID
    - number: Filter by grade number (1-12)

    List response includes section_count.
    """
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'number']
    ordering_fields = ['number', 'name']

    def get_queryset(self):
        """
        Get grades with filtering and section count annotation.

        Query params:
        - academic_year: Filter by academic year ID
        - number: Filter by grade number
        """
        from .models import Grade

        queryset = Grade.objects.annotate(
            section_count=Count('sections', distinct=True)
        ).all()
        queryset = scope_by_organization(queryset, self.request, 'academic_year__organization')

        # Apply filters
        academic_year = self.request.query_params.get('academic_year', None)
        number = self.request.query_params.get('number', None)

        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)
        if number:
            queryset = queryset.filter(number=number)

        return queryset.order_by('number')

    def get_serializer_class(self):
        from .serializers import GradeSerializer
        return GradeSerializer

    def get_permissions(self):
        """
        Admin only for create/update/delete, authenticated for read.
        """
        admin_actions = ['create', 'update', 'partial_update', 'destroy', 'clone',
                         'allocation_commit', 'create_exams']
        staff_actions = ['pool_students', 'allocation_preview']
        if self.action in admin_actions:
            self.permission_classes = [IsSchoolAdmin]
        elif self.action in staff_actions:
            self.permission_classes = [IsAdminOrStaff]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    @action(detail=True, methods=['post'], url_path='clone')
    def clone(self, request, pk=None):
        """
        Clone this grade to a new academic year.

        Creates a copy of the grade with all its sections and settings
        for a new academic year.

        Request body:
        {
            "target_academic_year_id": "<uuid>",
            "include_sections": true,
            "include_subjects": true
        }

        Requires admin permissions.
        """
        from .models import Grade, Section, AcademicYear

        grade = self.get_object()
        target_academic_year_id = request.data.get('target_academic_year_id')
        include_sections = request.data.get('include_sections', True)
        include_subjects = request.data.get('include_subjects', True)

        if not target_academic_year_id:
            return Response(
                {'error': 'target_academic_year_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            target_academic_year = scope_by_organization(
                AcademicYear.objects.all(), request).get(id=target_academic_year_id)
        except (AcademicYear.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Target academic year not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        with transaction.atomic():
            # Clone the grade
            new_grade = Grade.objects.create(
                number=grade.number,
                name=grade.name,
                academic_year=target_academic_year
            )

            # Clone subjects if requested
            if include_subjects:
                new_grade.subjects.set(grade.subjects.all())

            # Clone sections if requested
            sections_created = 0
            if include_sections:
                for section in grade.sections.all():
                    Section.objects.create(
                        grade=new_grade,
                        name=section.name,
                        room_layout=section.room_layout,
                        academic_year=target_academic_year
                        # Note: class_teacher is not cloned, must be assigned manually
                    )
                    sections_created += 1

        from .serializers import GradeSerializer
        serializer = GradeSerializer(new_grade)
        return Response({
            'message': f'Grade {grade.name} cloned successfully to {target_academic_year.name}',
            'grade': serializer.data,
            'sections_created': sections_created
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='pool-students')
    def pool_students(self, request, pk=None):
        """
        Get students enrolled in this grade but not yet assigned to a section.

        Returns list of pool students (enrollment.section = null).
        """
        grade = self.get_object()
        enrollments = StudentEnrollment.objects.filter(
            grade=grade,
            section__isnull=True,
            is_current=True,
        ).select_related('student')

        students = []
        for enrollment in enrollments:
            s = enrollment.student
            students.append({
                'id': str(s.id),
                'enrollment_id': str(enrollment.id),
                'first_name': s.first_name,
                'last_name': s.last_name,
                'gender': s.gender or 'other',
                'roll_number': enrollment.roll_number or '',
            })

        return Response({
            'count': len(students),
            'students': students,
        })

    @action(detail=True, methods=['post'], url_path='allocation-preview')
    def allocation_preview(self, request, pk=None):
        """
        Preview student allocation across sections without committing.

        Request body:
        {
            "constraints": {
                "gender_mode": "none" | "balanced",
                "sort_by": "roll_number" | "alphabetical" | "random"
            },
            "student_ids": null | ["uuid1", "uuid2"]
        }

        student_ids: null = batch mode (all pool students)
        student_ids: ["uuid"] = single-student or subset mode
        """
        from .allocation_engine import AllocationEngine, PoolStudent, SectionSlot

        grade = self.get_object()
        constraints = request.data.get('constraints') or {}
        student_ids = request.data.get('student_ids')

        # Get pool students
        pool_qs = StudentEnrollment.objects.filter(
            grade=grade,
            section__isnull=True,
            is_current=True,
        ).select_related('student')

        if student_ids:
            pool_qs = pool_qs.filter(student_id__in=student_ids)

        pool_students = [
            PoolStudent(
                id=str(e.student.id),
                enrollment_id=str(e.id),
                gender=e.student.gender or 'other',
                first_name=e.student.first_name,
                last_name=e.student.last_name,
                roll_number=e.roll_number or '',
            )
            for e in pool_qs
        ]

        # Get sections with capacity
        sections_qs = grade.sections.filter(is_active=True).select_related('room_layout')
        section_slots = []
        for s in sections_qs:
            cap = s.capacity or 0
            strength = s.current_strength
            section_slots.append(SectionSlot(
                id=str(s.id),
                name=s.name,
                capacity=cap,
                current_strength=strength,
                available=max(0, cap - strength),
            ))

        # Run engine
        engine = AllocationEngine(pool_students, section_slots, constraints)
        errors = engine.validate()
        if errors:
            return Response(
                {'error': 'Validation failed', 'details': errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if student_ids and len(student_ids) == 1 and len(pool_students) == 1:
            result = engine.run_single(pool_students[0])
        else:
            result = engine.run()

        # Format response
        return Response({
            'assignments': [
                {
                    'enrollment_id': a.enrollment_id,
                    'student_id': a.student_id,
                    'section_id': a.section_id,
                    'section_name': a.section_name,
                }
                for a in result.assignments
            ],
            'unassigned': [
                {
                    'student_id': s.id,
                    'student_name': f"{s.first_name} {s.last_name}",
                    'reason': 'No capacity',
                }
                for s in result.unassigned
            ],
            'statistics': {
                'sections': [
                    {
                        'section_id': stat.section_id,
                        'section_name': stat.section_name,
                        'current_strength': stat.current_strength,
                        'new_assignments': stat.new_assignments,
                        'total_after': stat.total_after,
                        'capacity': stat.capacity,
                        'fill_pct': stat.fill_pct,
                        'male': stat.male,
                        'female': stat.female,
                        'other': stat.other,
                    }
                    for stat in result.statistics
                ],
                'total_assigned': len(result.assignments),
                'total_unassigned': len(result.unassigned),
            },
            'warnings': result.warnings,
            'constraints_applied': result.constraints_applied,
        })

    @action(detail=True, methods=['post'], url_path='allocation-commit')
    def allocation_commit(self, request, pk=None):
        """
        Commit allocation assignments — updates enrollment sections.

        Request body:
        {
            "assignments": [
                {"enrollment_id": "...", "section_id": "..."}
            ]
        }
        """
        grade = self.get_object()
        assignments = request.data.get('assignments', [])

        if not assignments:
            return Response(
                {'error': 'No assignments provided'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate the payload shape, then all enrollment IDs and section IDs upfront
        if not isinstance(assignments, list) or not all(
            isinstance(a, dict) and a.get('enrollment_id') and a.get('section_id') for a in assignments
        ):
            return Response(
                {'error': 'Each assignment needs enrollment_id and section_id'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        enrollment_ids = [str(a['enrollment_id']) for a in assignments]
        section_ids = list(set(str(a['section_id']) for a in assignments))

        enrollments = {
            str(e.id): e
            for e in StudentEnrollment.objects.filter(
                id__in=enrollment_ids, grade=grade, is_current=True
            ).select_related('student')
        }
        sections = {
            str(s.id): s
            for s in Section.objects.filter(id__in=section_ids, grade=grade, is_active=True)
        }

        errors = []
        for a in assignments:
            if a['enrollment_id'] not in enrollments:
                errors.append(f"Enrollment {a['enrollment_id']} not found or not in this grade.")
            if a['section_id'] not in sections:
                errors.append(f"Section {a['section_id']} not found or not in this grade.")

        if errors:
            return Response(
                {'error': 'Validation failed', 'details': errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Capacity: don't push a section past its free seats
        per_section = defaultdict(int)
        for a in assignments:
            if enrollments[str(a['enrollment_id'])].section_id != sections[str(a['section_id'])].id:
                per_section[str(a['section_id'])] += 1
        for sid, count in per_section.items():
            section = sections[sid]
            if section.capacity is not None and count > max(0, section.capacity - section.current_strength):
                errors.append(f"Section {section.name} does not have room for {count} more students.")
        if errors:
            return Response(
                {'error': 'Validation failed', 'details': errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updated = 0
        with transaction.atomic():
            for a in assignments:
                enrollment = enrollments[a['enrollment_id']]
                section = sections[a['section_id']]
                enrollment.section = section
                enrollment.save(update_fields=['section', 'updated_at'])

                # Also update Student.current_section
                student = enrollment.student
                student.current_section = section
                student.save(update_fields=['current_section'])
                updated += 1

        return Response({
            'updated': updated,
            'errors': [],
        })

    @action(detail=True, methods=['post'], url_path='create-exams')
    def create_exams(self, request, pk=None):
        """
        Bulk create grade-level exams for all grade subjects.

        Request body (simplified — auto-create for all subjects):
        {
            "exam_type_id": "uuid",
            "default_max_marks": 100
        }

        Request body (detailed — per-subject config):
        {
            "exam_type_id": "uuid",
            "exams": [
                {"subject_id": "uuid", "exam_date": "2026-03-15", "max_marks": 100},
                {"subject_id": "uuid", "exam_date": "2026-03-16", "max_marks": 100}
            ]
        }
        """
        grade = self.get_object()
        exam_type_id = request.data.get('exam_type_id')

        if not exam_type_id:
            return Response(
                {'error': 'exam_type_id is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            exam_type = scope_by_organization(ExamType.objects.all(), request).get(id=exam_type_id)
        except (ExamType.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Exam type not found'},
                status=status.HTTP_404_NOT_FOUND,
            )

        exams_data = request.data.get('exams')
        default_max_marks = request.data.get('default_max_marks', exam_type.default_max_marks or 100)

        created_exams = []
        skipped = []

        with transaction.atomic():
            if exams_data:
                # Detailed mode: create per-subject exams
                for exam_entry in exams_data:
                    subject_id = exam_entry.get('subject_id')
                    try:
                        subject = scope_by_organization(Subject.objects.all(), request).get(id=subject_id)
                    except (Subject.DoesNotExist, DjangoValidationError, ValueError):
                        skipped.append({'subject_id': subject_id, 'reason': 'Subject not found'})
                        continue

                    # Check for duplicate
                    if Exam.objects.filter(
                        exam_type=exam_type,
                        academic_year=grade.academic_year,
                        grade=grade,
                        subject=subject,
                        section__isnull=True,
                    ).exists():
                        skipped.append({
                            'subject_id': str(subject_id),
                            'reason': f'Exam already exists for {subject.name}',
                        })
                        continue

                    exam = Exam.objects.create(
                        exam_type=exam_type,
                        academic_year=grade.academic_year,
                        grade=grade,
                        section=None,
                        subject=subject,
                        max_marks=exam_entry.get('max_marks', default_max_marks),
                        exam_date=exam_entry.get('exam_date'),
                    )
                    created_exams.append(exam)
            else:
                # Simplified mode: create for all grade subjects
                for subject in grade.subjects.all():
                    if Exam.objects.filter(
                        exam_type=exam_type,
                        academic_year=grade.academic_year,
                        grade=grade,
                        subject=subject,
                        section__isnull=True,
                    ).exists():
                        skipped.append({
                            'subject_id': str(subject.id),
                            'reason': f'Exam already exists for {subject.name}',
                        })
                        continue

                    exam = Exam.objects.create(
                        exam_type=exam_type,
                        academic_year=grade.academic_year,
                        grade=grade,
                        section=None,
                        subject=subject,
                        max_marks=default_max_marks,
                    )
                    created_exams.append(exam)

        return Response({
            'created': len(created_exams),
            'skipped': len(skipped),
            'exams': [
                {
                    'id': str(e.id),
                    'subject': e.subject.name,
                    'exam_date': e.exam_date,
                    'max_marks': float(e.max_marks),
                    'name': e.name,
                }
                for e in created_exams
            ],
            'skipped_details': skipped,
        }, status=status.HTTP_201_CREATED)


class SectionViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for Section management.

    Provides full CRUD operations plus custom actions:
    - assign_class_teacher: Assign or update class teacher for section

    Filters:
    - grade: Filter by grade ID
    - academic_year: Filter by academic year ID
    - class_teacher: Filter by class teacher ID

    List response includes:
    - student_count: Number of students enrolled
    - capacity_utilization: Percentage of capacity used
    """
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'grade__name']
    ordering_fields = ['name', 'grade__number']

    def get_queryset(self):
        """
        Get sections with filtering and statistics.

        Query params:
        - grade: Filter by grade ID
        - academic_year: Filter by academic year ID
        - class_teacher: Filter by class teacher ID
        """
        from .models import Section

        queryset = Section.objects.select_related(
            'grade', 'academic_year', 'class_teacher'
        ).annotate(
            student_count=Count('students', distinct=True, filter=Q(students__status='active'))
        ).all()
        queryset = scope_by_organization(queryset, self.request, 'academic_year__organization')

        # Apply filters
        grade_id = self.request.query_params.get('grade', None)
        academic_year = self.request.query_params.get('academic_year', None)
        class_teacher = self.request.query_params.get('class_teacher', None)

        if grade_id:
            queryset = queryset.filter(grade_id=grade_id)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)
        if class_teacher:
            queryset = queryset.filter(class_teacher_id=class_teacher)

        return queryset.order_by('grade__number', 'name')

    def get_serializer_class(self):
        from .serializers import SectionSerializer
        return SectionSerializer

    def get_permissions(self):
        """
        Admin only for create/update/delete, authenticated for read.
        """
        admin_actions = ['create', 'update', 'partial_update', 'destroy',
                         'assign_class_teacher', 'remove_subject_override']
        if self.action in admin_actions or (
            self.action == 'subject_overrides' and self.request.method == 'POST'
        ):
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    @action(detail=True, methods=['post'], url_path='assign-class-teacher')
    def assign_class_teacher(self, request, pk=None):
        """
        Assign or update the class teacher for this section.

        Request body:
        {
            "class_teacher_id": "<uuid>"  // UserProfile ID with teacher role
        }

        To remove class teacher, send null or omit class_teacher_id.
        Requires admin permissions.
        """
        from .models import Section
        from accounts.models import UserProfile

        section = self.get_object()
        class_teacher_id = request.data.get('class_teacher_id')

        if class_teacher_id:
            from django.core.exceptions import ValidationError as DjangoValidationError
            teachers = UserProfile.objects.filter(organization=request.organization)
            try:
                class_teacher = teachers.get(id=class_teacher_id)
            except (UserProfile.DoesNotExist, DjangoValidationError, ValueError):
                # Frontend may send EmployeeProfile ID — resolve via User FK
                try:
                    from hr.models import EmployeeProfile
                    emp = EmployeeProfile.objects.select_related('user').get(id=class_teacher_id)
                    class_teacher = teachers.get(user=emp.user)
                except (EmployeeProfile.DoesNotExist, UserProfile.DoesNotExist,
                        DjangoValidationError, ValueError):
                    return Response(
                        {'error': 'Class teacher not found'},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # Validate teacher role
            if class_teacher.role not in ['school_staff', 'school_admin', 'teacher']:
                return Response(
                    {'error': 'Selected user does not have a teacher role'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            section.class_teacher = class_teacher
            section.save()

            message = f'Class teacher {class_teacher.full_name} assigned to {section.grade.name}-{section.name}'
        else:
            # Remove class teacher
            section.class_teacher = None
            section.save()
            message = f'Class teacher removed from {section.grade.name}-{section.name}'

        from .serializers import SectionSerializer
        serializer = SectionSerializer(section)
        return Response({
            'message': message,
            'section': serializer.data
        })

    @action(detail=True, methods=['get'], url_path='seating')
    def seating(self, request, pk=None):
        """
        Get section seating data: section info, room layout with desks,
        seating assignments, and unassigned students.
        """
        section = self.get_object()

        if not section.room_layout:
            from .serializers import SectionSerializer
            return Response({
                'section': SectionSerializer(section).data,
                'room_layout': None,
                'seating_assignments': [],
                'unassigned_students': [],
            })

        room_layout = section.room_layout
        assignments = SeatingAssignment.objects.filter(
            section=section
        ).select_related('student', 'desk').prefetch_related('student__photos').order_by('desk__row', 'desk__column', 'position')

        assigned_student_ids = set(assignments.values_list('student_id', flat=True))
        unassigned = section.students.filter(
            status='active'
        ).exclude(id__in=assigned_student_ids).prefetch_related('photos').order_by('roll_number')

        def get_student_photo_url(student):
            photo = student.photos.filter(is_current=True, status='approved').first()
            if photo and photo.image:
                return sign_file_url(request, photo.image)
            return None

        unassigned_data = [{
            'id': str(s.id),
            'first_name': s.first_name,
            'last_name': s.last_name,
            'roll_number': s.roll_number,
            'admission_number': s.admission_number,
            'gender': s.gender,
            'photo_url': get_student_photo_url(s),
        } for s in unassigned]

        from .serializers import SectionSerializer
        return Response({
            'section': SectionSerializer(section).data,
            'room_layout': RoomLayoutDetailSerializer(room_layout).data,
            'seating_assignments': SeatingAssignmentSerializer(assignments, many=True, context={'request': request}).data,
            'unassigned_students': unassigned_data,
        })

    @action(detail=True, methods=['get', 'post'], url_path='subject-overrides')
    def subject_overrides(self, request, pk=None):
        """
        GET: List subject overrides for this section.
        POST: Add a subject override (add or exclude a subject).

        POST body:
        {
            "subject_id": "uuid",
            "override_type": "add" | "exclude",
            "reason": "Optional reason"
        }
        """
        section = self.get_object()

        if request.method == 'GET':
            overrides = SectionSubjectOverride.objects.filter(
                section=section
            ).select_related('subject', 'created_by')

            return Response({
                'section_id': str(section.id),
                'section_name': section.full_name,
                'has_overrides': overrides.exists(),
                'overrides': [
                    {
                        'id': str(o.id),
                        'subject_id': str(o.subject_id),
                        'subject_name': o.subject.name,
                        'override_type': o.override_type,
                        'reason': o.reason,
                        'created_by': str(o.created_by) if o.created_by else None,
                        'created_at': o.created_at.isoformat(),
                    }
                    for o in overrides
                ],
                'effective_subjects': [
                    {
                        'id': str(s.id),
                        'name': s.name,
                        'code': s.code if hasattr(s, 'code') else '',
                    }
                    for s in section.effective_subjects
                ],
            })

        # POST — add override (admin only: enforced in get_permissions)
        subject_id = request.data.get('subject_id')
        override_type = request.data.get('override_type')
        reason = request.data.get('reason', '')

        if not subject_id or override_type not in ('add', 'exclude'):
            return Response(
                {'error': 'subject_id and override_type (add/exclude) are required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            subject = scope_by_organization(Subject.objects.all(), request).get(id=subject_id)
        except (Subject.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Subject not found'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Check for duplicate
        if SectionSubjectOverride.objects.filter(
            section=section, subject=subject
        ).exists():
            return Response(
                {'error': f'Override already exists for {subject.name} in this section'},
                status=status.HTTP_409_CONFLICT,
            )

        # Get created_by profile
        from accounts.models import UserProfile
        created_by = UserProfile.objects.filter(user=request.user).first()

        override = SectionSubjectOverride.objects.create(
            section=section,
            subject=subject,
            override_type=override_type,
            reason=reason,
            created_by=created_by,
        )

        return Response({
            'id': str(override.id),
            'subject_name': subject.name,
            'override_type': override_type,
            'message': f"Subject '{subject.name}' {override.get_override_type_display().lower()} for {section.full_name}",
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path='subject-overrides/(?P<override_id>[^/.]+)')
    def remove_subject_override(self, request, pk=None, override_id=None):
        """Remove a subject override from this section."""
        section = self.get_object()

        try:
            override = SectionSubjectOverride.objects.get(
                id=override_id, section=section
            )
        except SectionSubjectOverride.DoesNotExist:
            return Response(
                {'error': 'Override not found'},
                status=status.HTTP_404_NOT_FOUND,
            )

        subject_name = override.subject.name
        override.delete()

        return Response({
            'message': f"Subject override for '{subject_name}' removed from {section.full_name}",
        })

# This file contains Phase B ViewSets to be merged into views.py
# Append this content to the end of academics/views.py

# =============================================================================
# PHASE B: STUDENT CORE VIEWSETS (Enrollment & Photo Management)
# =============================================================================

def _restrict_to_own_students(queryset, request, student_path):
    """Students see only themselves, parents only their linked children; staff/admin see all."""
    role = get_role(request.user)
    if role == 'student':
        return queryset.filter(**{f'{student_path}user_profile__user': request.user})
    if role == 'parent':
        from .models_safety import parent_links_q
        return queryset.filter(**{f'{student_path}pk__in': parent_links_q(request.user.profile).values('student_id')})
    return queryset


class StudentEnrollmentViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for StudentEnrollment management.

    Provides full CRUD operations plus custom actions:
    - promote: Move student to next grade
    - transfer_section: Move student within same grade
    - withdraw: Mark student as withdrawn

    Filters:
    - student: Filter by student ID
    - section: Filter by section ID
    - academic_year: Filter by academic year ID
    - is_current: Filter current enrollments
    - status: Filter by enrollment status

    Permissions:
    - Read: Authenticated users
    - Write: Admin only
    """
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'student__organization'
    queryset = StudentEnrollment.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']
    ordering_fields = ['enrolled_date', 'roll_number', 'created_at']

    def get_serializer_class(self):
        from .serializers import StudentEnrollmentSerializer, StudentEnrollmentCreateSerializer
        if self.action == 'create':
            return StudentEnrollmentCreateSerializer
        return StudentEnrollmentSerializer

    def get_queryset(self):
        from .models import StudentEnrollment

        queryset = scope_by_organization(StudentEnrollment.objects.select_related(
            'student', 'section', 'section__grade', 'academic_year', 'enrolled_by'
        ).all(), self.request, self.tenant_lookup)
        queryset = _restrict_to_own_students(queryset, self.request, 'student__')

        # Apply filters
        student_id = self.request.query_params.get('student', None)
        section_id = self.request.query_params.get('section', None)
        academic_year_id = self.request.query_params.get('academic_year', None)
        is_current = self.request.query_params.get('is_current', None)
        status_filter = self.request.query_params.get('status', None)

        if student_id:
            queryset = queryset.filter(student_id=student_id)
        if section_id:
            queryset = queryset.filter(section_id=section_id)
        if academic_year_id:
            queryset = queryset.filter(academic_year_id=academic_year_id)
        if is_current is not None:
            queryset = queryset.filter(is_current=is_current.lower() == 'true')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        return queryset.order_by('-academic_year__start_date', 'section', 'roll_number')

    def get_permissions(self):
        """Admin only for create/update/delete, authenticated for read"""
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'promote', 'transfer_section', 'withdraw']:
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        """Prevent direct deletion - use withdraw action instead"""
        return Response(
            {'error': 'Cannot delete enrollments. Use the withdraw action instead.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    @action(detail=True, methods=['post'], url_path='promote')
    def promote(self, request, pk=None):
        """
        Promote student to next grade.

        Request body:
        {
            "target_section_id": "<uuid>",  // Section in next grade
            "target_academic_year_id": "<uuid>",  // Next academic year
            "roll_number": 5,  // Optional: roll number in new section
            "enrolled_date": "2026-06-01"  // Optional: enrollment date
        }

        Requires admin permissions.
        """
        from .models import StudentEnrollment, Section, AcademicYear
        from datetime import date

        enrollment = self.get_object()
        target_section_id = request.data.get('target_section_id')
        target_academic_year_id = request.data.get('target_academic_year_id')
        roll_number = request.data.get('roll_number')
        enrolled_date = request.data.get('enrolled_date', date.today().isoformat())

        if not target_section_id or not target_academic_year_id:
            return Response(
                {'error': 'target_section_id and target_academic_year_id are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            target_section = _org_sections(request).get(id=target_section_id)
            target_academic_year = scope_by_organization(AcademicYear.objects.all(), request).get(
                id=target_academic_year_id)
        except (Section.DoesNotExist, AcademicYear.DoesNotExist, ValueError, ValidationError) as e:
            return Response(
                {'error': 'Target section or academic year not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if target_section.academic_year_id != target_academic_year.id:
            return Response(
                {'error': 'Target section does not belong to the target academic year'},
                status=status.HTTP_400_BAD_REQUEST
            )
        if (target_academic_year.id == enrollment.academic_year_id or
                StudentEnrollment.objects.filter(
                    student=enrollment.student, academic_year=target_academic_year).exists()):
            return Response(
                {'error': 'Student is already enrolled in the target academic year. '
                          'Use transfer-section to change sections within a year.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        if roll_number is None or str(roll_number).strip() == '':
            roll_number = enrollment.student.roll_number or ''

        with transaction.atomic():
            # Mark current enrollment as promoted
            enrollment.status = 'promoted'
            enrollment.exit_reason = 'promoted'
            enrollment.is_current = False
            enrollment.exit_date = date.today()
            enrollment.save()

            # Create new enrollment
            new_enrollment = StudentEnrollment.objects.create(
                student=enrollment.student,
                grade=target_section.grade,
                section=target_section,
                academic_year=target_academic_year,
                roll_number=str(roll_number),
                enrolled_date=enrolled_date,
                status='active',
                is_current=True,
                enrolled_by=request.user.profile if hasattr(request.user, 'profile') else None
            )

            # Update student's current_section
            enrollment.student.current_section = target_section
            enrollment.student.academic_year = target_academic_year
            enrollment.student.save(update_fields=['current_section', 'academic_year'])

        from .serializers import StudentEnrollmentSerializer
        serializer = StudentEnrollmentSerializer(new_enrollment)
        return Response({
            'message': f'Student promoted to {target_section.full_name}',
            'enrollment': serializer.data
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='transfer-section')
    def transfer_section(self, request, pk=None):
        """
        Transfer student to a different section within the same grade.

        Request body:
        {
            "target_section_id": "<uuid>",  // New section (same grade)
            "roll_number": 5,  // Optional: roll number in new section
            "reason": "Section merge"  // Optional: transfer reason
        }

        Requires admin permissions.
        """
        from .models import StudentEnrollment, Section
        from datetime import date

        enrollment = self.get_object()
        target_section_id = request.data.get('target_section_id')
        roll_number = request.data.get('roll_number')
        reason = request.data.get('reason', '')

        if not target_section_id:
            return Response(
                {'error': 'target_section_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            target_section = _org_sections(request).get(id=target_section_id)
        except (Section.DoesNotExist, ValueError, ValidationError):
            return Response(
                {'error': 'Target section not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # A student still in the class pool has no section to transfer from
        if enrollment.section is None:
            return Response(
                {'error': 'Student is in the class pool and has no section yet. Assign a section instead.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate same grade
        if target_section.grade_id != enrollment.section.grade_id:
            return Response(
                {'error': 'Target section must be in the same grade. Use promote action for different grades.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # One enrollment per student per academic year: the enrollment moves to
        # the new section (the move is kept in its notes).
        with transaction.atomic():
            old_section_name = enrollment.section.full_name
            enrollment.section = target_section
            if roll_number is not None and str(roll_number).strip() != '':
                enrollment.roll_number = str(roll_number)
            note = f"Transferred from {old_section_name} to {target_section.full_name} on {date.today().isoformat()}. Reason: {reason}"
            enrollment.notes = f"{enrollment.notes}\n{note}".strip()
            enrollment.save()
            new_enrollment = enrollment

            # Update student's current_section
            enrollment.student.current_section = target_section
            if enrollment.roll_number:
                enrollment.student.roll_number = enrollment.roll_number
            enrollment.student.save(update_fields=['current_section', 'roll_number'])

        from .serializers import StudentEnrollmentSerializer
        serializer = StudentEnrollmentSerializer(new_enrollment)
        return Response({
            'message': f'Student transferred to {target_section.full_name}',
            'enrollment': serializer.data
        })

    @action(detail=True, methods=['post'], url_path='withdraw')
    def withdraw(self, request, pk=None):
        """
        Mark student enrollment as withdrawn.

        Request body:
        {
            "reason": "Family relocation",  // Optional: withdrawal reason
            "exit_date": "2026-03-15"  // Optional: withdrawal date (defaults to today)
        }

        Requires admin permissions.
        """
        from datetime import date

        enrollment = self.get_object()
        reason = request.data.get('reason', '')
        exit_date_str = request.data.get('exit_date')

        if exit_date_str:
            try:
                exit_date = date.fromisoformat(exit_date_str)
            except ValueError:
                return Response(
                    {'error': 'Invalid exit_date format. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
        else:
            exit_date = date.today()

        with transaction.atomic():
            enrollment.status = 'withdrawn'
            enrollment.exit_reason = 'dropped'
            enrollment.is_current = False
            enrollment.exit_date = exit_date
            enrollment.notes = f"{enrollment.notes}\nWithdrawn. Reason: {reason}".strip()
            enrollment.save()

            # Update student status
            enrollment.student.status = 'inactive'
            enrollment.student.current_section = None
            enrollment.student.save(update_fields=['status', 'current_section'])

        from .serializers import StudentEnrollmentSerializer
        serializer = StudentEnrollmentSerializer(enrollment)
        return Response({
            'message': 'Student enrollment marked as withdrawn',
            'enrollment': serializer.data
        })


class StudentPhotoViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for StudentPhoto management with approval workflow.

    Provides full CRUD operations plus custom actions:
    - approve: Admin approves photo, sets as current
    - reject: Admin rejects photo with reason
    - expire_old: Batch expire photos from previous years
    - pending_approval: List all pending photos for admin queue

    Filters:
    - student: Filter by student ID
    - status: Filter by approval status
    - academic_year: Filter by academic year ID
    - is_current: Filter current photos

    Permissions:
    - Read: Authenticated users
    - Upload: Admin or Teacher assigned to student's section
    - Approve/Reject: Admin only
    """
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'student__organization'
    queryset = StudentPhoto.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']
    ordering_fields = ['uploaded_at', 'approved_at']

    def get_serializer_class(self):
        from .serializers import StudentPhotoSerializer, StudentPhotoUploadSerializer
        if self.action == 'create':
            return StudentPhotoUploadSerializer
        return StudentPhotoSerializer

    def get_queryset(self):
        from .models import StudentPhoto

        queryset = scope_by_organization(StudentPhoto.objects.select_related(
            'student', 'academic_year', 'uploaded_by', 'approved_by'
        ).all(), self.request, self.tenant_lookup)
        queryset = _restrict_to_own_students(queryset, self.request, 'student__')

        # Apply filters
        student_id = self.request.query_params.get('student', None)
        status_filter = self.request.query_params.get('status', None)
        academic_year_id = self.request.query_params.get('academic_year', None)
        is_current = self.request.query_params.get('is_current', None)

        if student_id:
            queryset = queryset.filter(student_id=student_id)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if academic_year_id:
            queryset = queryset.filter(academic_year_id=academic_year_id)
        if is_current is not None:
            queryset = queryset.filter(is_current=is_current.lower() == 'true')

        return queryset.order_by('-uploaded_at')

    def get_permissions(self):
        """
        Permissions:
        - Read: Authenticated
        - Create: Admin or Teacher
        - Approve/Reject/Expire: Admin only
        """
        if self.action in ['approve', 'reject', 'expire_old', 'pending_approval']:
            self.permission_classes = [IsSchoolAdmin]
        elif self.action in ['create', 'update', 'partial_update', 'destroy']:
            self.permission_classes = [IsAdminOrStaff]  # teachers may upload; approval stays admin-only
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        """
        Approve student photo and set as current.

        Requires admin permissions.
        """
        from datetime import datetime

        photo = self.get_object()

        if photo.status == 'approved':
            return Response(
                {'error': 'Photo is already approved'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            photo.status = 'approved'
            photo.is_current = True
            photo.approved_by = request.user.profile if hasattr(request.user, 'profile') else None
            photo.approved_at = timezone.now()
            photo.save()

            # Update student's photo field (for backward compatibility)
            photo.student.photo = photo.image
            photo.student.save(update_fields=['photo'])

        from .serializers import StudentPhotoSerializer
        serializer = StudentPhotoSerializer(photo)
        return Response({
            'message': 'Photo approved and set as current',
            'photo': serializer.data
        })

    @action(detail=True, methods=['post'], url_path='reject')
    def reject(self, request, pk=None):
        """
        Reject student photo with reason.

        Request body:
        {
            "reason": "Photo quality is poor"
        }

        Requires admin permissions.
        """
        from datetime import datetime

        photo = self.get_object()
        reason = request.data.get('reason', '')

        if not reason:
            return Response(
                {'error': 'Rejection reason is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if photo.status == 'rejected':
            return Response(
                {'error': 'Photo is already rejected'},
                status=status.HTTP_400_BAD_REQUEST
            )

        photo.status = 'rejected'
        photo.is_current = False
        photo.rejection_reason = reason
        photo.approved_by = request.user.profile if hasattr(request.user, 'profile') else None
        photo.approved_at = timezone.now()
        photo.save()

        from .serializers import StudentPhotoSerializer
        serializer = StudentPhotoSerializer(photo)
        return Response({
            'message': 'Photo rejected',
            'photo': serializer.data
        })

    @action(detail=False, methods=['post'], url_path='expire-old')
    def expire_old(self, request):
        """
        Batch expire photos from previous academic years.

        Request body:
        {
            "academic_year_id": "<uuid>",  // Optional: expire photos before this year
            "exclude_current": true  // Optional: keep is_current photos (default: true)
        }

        Requires admin permissions.
        """
        from .models import StudentPhoto, AcademicYear

        academic_year_id = request.data.get('academic_year_id')
        exclude_current = request.data.get('exclude_current', True)

        queryset = self.get_queryset().filter(status='approved')

        if exclude_current:
            queryset = queryset.filter(is_current=False)

        if academic_year_id:
            try:
                academic_year = scope_by_organization(AcademicYear.objects.all(), request).get(id=academic_year_id)
                # Expire all photos from years before the specified year
                queryset = queryset.filter(
                    academic_year__start_date__lt=academic_year.start_date
                )
            except (AcademicYear.DoesNotExist, ValueError, ValidationError):
                return Response(
                    {'error': 'Academic year not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        updated_count = queryset.update(status='expired')

        return Response({
            'message': f'Expired {updated_count} photos',
            'count': updated_count
        })

    @action(detail=False, methods=['get'], url_path='pending-approval')
    def pending_approval(self, request):
        """
        Get all photos pending approval (admin queue).

        Returns photos with status='pending' ordered by upload date.

        Requires admin permissions.
        """
        from .models import StudentPhoto

        pending_photos = self.get_queryset().filter(
            status='pending'
        ).select_related(
            'student', 'academic_year', 'uploaded_by'
        ).order_by('uploaded_at')

        from .serializers import StudentPhotoSerializer
        serializer = StudentPhotoSerializer(pending_photos, many=True)

        return Response({
            'count': pending_photos.count(),
            'photos': serializer.data
        })


# =============================================================================
# EXTENDED STUDENT VIEWSET (Phase B Actions)
# =============================================================================

# Add these custom actions to the existing StudentViewSet by creating a mixin
# that can be applied to StudentViewSet

class StudentPhotoMixin:
    """Mixin to add photo-related actions to StudentViewSet"""

    @action(detail=True, methods=['post'], url_path='upload-photo')
    def upload_photo(self, request, pk=None):
        """
        Shortcut to upload photo for a student.

        Request body (multipart/form-data):
        {
            "image": <file>,
            "academic_year_id": "<uuid>"  // Optional: defaults to current academic year
        }

        Requires admin or teacher permissions.
        """
        from .models import StudentPhoto
        from .serializers import StudentPhotoUploadSerializer, get_current_academic_year

        student = self.get_object()
        academic_year_id = request.data.get('academic_year_id')

        if not academic_year_id:
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            academic_year_id = academic_year.id

        # Prepare data for serializer
        data = {
            'student': str(student.id),
            'academic_year': str(academic_year_id),
            'image': request.data.get('image')
        }

        serializer = StudentPhotoUploadSerializer(data=data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        photo = serializer.save()

        from .serializers import StudentPhotoSerializer
        response_serializer = StudentPhotoSerializer(photo)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='enrollment-history')
    def enrollment_history(self, request, pk=None):
        """
        Get student's complete enrollment history across all academic years.

        Returns all StudentEnrollment records for this student.
        """
        from .models import StudentEnrollment
        from .serializers import StudentEnrollmentSerializer

        student = self.get_object()
        enrollments = StudentEnrollment.objects.filter(
            student=student
        ).select_related(
            'section', 'section__grade', 'academic_year'
        ).order_by('-academic_year__start_date')

        serializer = StudentEnrollmentSerializer(enrollments, many=True)
        return Response({
            'student_id': str(student.id),
            'student_name': f"{student.first_name} {student.last_name}",
            'enrollment_history': serializer.data
        })

    @action(detail=False, methods=['post'], url_path='generate-admission-number')
    def generate_admission_number(self, request):
        """
        Generate next admission number based on school settings.

        Request body:
        {
            "year": 2026  // Optional: year for admission number (defaults to current year)
        }

        Returns:
        {
            "admission_number": "SVP26001"
        }

        Requires admin permissions.
        """
        from .models import SchoolSettings, Student
        from datetime import datetime

        # Get year from request or use current year
        year = request.data.get('year')
        if not year:
            year = timezone.localdate().year

        # Get school settings
        settings = SchoolSettings.objects.first()
        prefix = settings.admission_number_prefix if settings else 'SVP'

        # Get last admission number for this year
        year_prefix = f"{prefix}{str(year)[-2:]}"
        last_student = Student.objects.filter(
            admission_number__startswith=year_prefix
        ).order_by('admission_number').last()

        if last_student:
            # Extract sequence number and increment
            try:
                last_sequence = int(last_student.admission_number[len(year_prefix):])
                next_sequence = last_sequence + 1
            except (ValueError, IndexError):
                next_sequence = 1
        else:
            next_sequence = 1

        admission_number = f"{year_prefix}{next_sequence:03d}"

        return Response({
            'admission_number': admission_number,
            'prefix': prefix,
            'year': year,
            'sequence': next_sequence
        })


# Apply the mixin to existing StudentViewSet
# This can be done by modifying the StudentViewSet class definition to include the mixin:
# class StudentViewSet(StudentPhotoMixin, viewsets.ModelViewSet):
#     ...


# =============================================================================
# PHASE C: TEACHER ASSIGNMENT VIEWSETS
# =============================================================================

class ClassTeacherViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for ClassTeacher assignment management.

    Provides full CRUD operations plus custom actions:
    - by_section: List class teachers grouped by section
    - unassigned_sections: Sections without a primary class teacher

    Filters:
    - academic_year: Filter by academic year ID
    - section: Filter by section ID
    - grade: Filter by section's grade ID
    - teacher: Filter by teacher ID
    - is_primary: Filter by is_primary status (true/false)

    Permissions:
    - Authenticated users for all operations
    """
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'academic_year__organization'
    queryset = ClassTeacher.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['teacher__user__first_name', 'teacher__user__last_name', 'section__name']

    def get_permissions(self):
        # Everyone in the school may look; only school admins assign teachers
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsAuthenticated]
        return super().get_permissions()
    ordering_fields = ['section__grade__display_order', 'section__name', 'assigned_at']

    def get_serializer_class(self):
        from .serializers import (
            ClassTeacherListSerializer,
            ClassTeacherDetailSerializer,
            ClassTeacherCreateSerializer
        )
        if self.action == 'list':
            return ClassTeacherListSerializer
        elif self.action == 'retrieve':
            return ClassTeacherDetailSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return ClassTeacherCreateSerializer
        return ClassTeacherListSerializer

    def get_queryset(self):
        from .models import ClassTeacher

        queryset = scope_by_organization(ClassTeacher.objects.select_related(
            'section', 'section__grade', 'teacher', 'teacher__user',
            'academic_year', 'assigned_by'
        ).all(), self.request, self.tenant_lookup)

        # Apply filters
        academic_year_id = self.request.query_params.get('academic_year', None)
        section_id = self.request.query_params.get('section', None)
        grade_id = self.request.query_params.get('grade', None)
        teacher_id = self.request.query_params.get('teacher', None)
        is_primary = self.request.query_params.get('is_primary', None)

        if academic_year_id:
            queryset = queryset.filter(academic_year_id=academic_year_id)
        if section_id:
            queryset = queryset.filter(section_id=section_id)
        if grade_id:
            queryset = queryset.filter(section__grade_id=grade_id)
        if teacher_id:
            queryset = queryset.filter(teacher_id=teacher_id)
        if is_primary is not None:
            queryset = queryset.filter(is_primary=is_primary.lower() == 'true')

        return queryset.order_by('section__grade__display_order', 'section__name', '-is_primary')

    @action(detail=False, methods=['get'], url_path='by-section')
    def by_section(self, request):
        """
        List class teachers grouped by section for an academic year.

        Query params:
        - academic_year: Academic year ID (required)

        Returns:
        {
            "academic_year": "<uuid>",
            "sections": [
                {
                    "section_id": "<uuid>",
                    "section_name": "5A",
                    "grade_number": 5,
                    "primary_teacher": {...},
                    "assistant_teachers": [...]
                },
                ...
            ]
        }
        """
        from .models import ClassTeacher, AcademicYear, Section
        from .serializers import get_current_academic_year

        academic_year_id = request.query_params.get('academic_year')

        if not academic_year_id:
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            academic_year_id = academic_year.id
        else:
            try:
                academic_year = AcademicYear.objects.get(id=academic_year_id)
            except AcademicYear.DoesNotExist:
                return Response(
                    {'error': 'Academic year not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get all sections for this academic year
        sections = Section.objects.filter(
            academic_year=academic_year,
            is_active=True
        ).select_related('grade').order_by('grade__display_order', 'name')

        result_sections = []
        for section in sections:
            # Get primary class teacher
            primary_assignment = ClassTeacher.objects.filter(
                section=section,
                academic_year=academic_year,
                is_primary=True
            ).select_related('teacher', 'teacher__user').first()

            # Get assistant class teachers
            assistant_assignments = ClassTeacher.objects.filter(
                section=section,
                academic_year=academic_year,
                is_primary=False
            ).select_related('teacher', 'teacher__user')

            section_data = {
                'section_id': str(section.id),
                'section_name': section.name,
                'section_full_name': section.full_name,
                'grade_number': section.grade.number,
                'grade_name': section.grade.name,
                'primary_teacher': None,
                'assistant_teachers': []
            }

            if primary_assignment:
                section_data['primary_teacher'] = {
                    'assignment_id': str(primary_assignment.id),
                    'teacher_id': str(primary_assignment.teacher.id),
                    'teacher_name': primary_assignment.teacher.full_name,
                    'teacher_email': primary_assignment.teacher.user.email if primary_assignment.teacher.user else None,
                    'assigned_at': primary_assignment.assigned_at,
                }

            section_data['assistant_teachers'] = [{
                'assignment_id': str(assignment.id),
                'teacher_id': str(assignment.teacher.id),
                'teacher_name': assignment.teacher.full_name,
                'teacher_email': assignment.teacher.user.email if assignment.teacher.user else None,
                'assigned_at': assignment.assigned_at,
            } for assignment in assistant_assignments]

            result_sections.append(section_data)

        return Response({
            'academic_year_id': str(academic_year.id),
            'academic_year_name': academic_year.name,
            'sections': result_sections
        })

    @action(detail=False, methods=['get'], url_path='unassigned-sections')
    def unassigned_sections(self, request):
        """
        Get sections without a primary class teacher.

        Query params:
        - academic_year: Academic year ID (optional, defaults to current)

        Returns:
        {
            "academic_year": "<uuid>",
            "unassigned_sections": [
                {
                    "section_id": "<uuid>",
                    "section_name": "5B",
                    "grade_number": 5,
                    "has_assistant": false
                },
                ...
            ]
        }
        """
        from .models import ClassTeacher, AcademicYear, Section
        from .serializers import get_current_academic_year

        academic_year_id = request.query_params.get('academic_year')

        if not academic_year_id:
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            academic_year_id = academic_year.id
        else:
            try:
                academic_year = AcademicYear.objects.get(id=academic_year_id)
            except AcademicYear.DoesNotExist:
                return Response(
                    {'error': 'Academic year not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get all sections for this academic year
        all_sections = Section.objects.filter(
            academic_year=academic_year,
            is_active=True
        ).select_related('grade')

        # Get sections with primary class teachers
        sections_with_primary = ClassTeacher.objects.filter(
            academic_year=academic_year,
            is_primary=True
        ).values_list('section_id', flat=True)

        # Filter sections without primary class teacher
        unassigned_sections = all_sections.exclude(id__in=sections_with_primary)

        result = []
        for section in unassigned_sections:
            # Check if section has any assistant class teachers
            has_assistant = ClassTeacher.objects.filter(
                section=section,
                academic_year=academic_year,
                is_primary=False
            ).exists()

            result.append({
                'section_id': str(section.id),
                'section_name': section.name,
                'section_full_name': section.full_name,
                'grade_number': section.grade.number,
                'grade_name': section.grade.name,
                'capacity': section.capacity,
                'current_strength': section.current_strength,
                'has_assistant': has_assistant
            })

        return Response({
            'academic_year_id': str(academic_year.id),
            'academic_year_name': academic_year.name,
            'count': len(result),
            'unassigned_sections': result
        })


class SubjectTeacherViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for SubjectTeacher assignment management.

    Provides full CRUD operations plus custom actions:
    - by_teacher: Group assignments by teacher (teacher's schedule)
    - by_subject: Group assignments by subject across sections
    - toggle_active: Toggle is_active status

    Filters:
    - academic_year: Filter by academic year ID
    - section: Filter by section ID
    - grade: Filter by section's grade ID
    - subject: Filter by subject ID
    - teacher: Filter by teacher ID
    - is_active: Filter by is_active status (true/false)

    Permissions:
    - Authenticated users for all operations
    """
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'academic_year__organization'
    queryset = SubjectTeacher.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        'teacher__user__first_name', 'teacher__user__last_name',
        'subject__name', 'subject__code',
        'section__name'
    ]
    ordering_fields = ['section__grade__display_order', 'section__name', 'subject__name', 'assigned_at']

    def get_permissions(self):
        # Everyone in the school may look; only school admins assign teachers
        write = self.action in ('create', 'update', 'partial_update', 'destroy', 'toggle_active')
        self.permission_classes = [IsSchoolAdmin] if write else [IsAuthenticated]
        return super().get_permissions()

    def get_serializer_class(self):
        from .serializers import (
            SubjectTeacherListSerializer,
            SubjectTeacherDetailSerializer,
            SubjectTeacherCreateSerializer
        )
        if self.action == 'list':
            return SubjectTeacherListSerializer
        elif self.action == 'retrieve':
            return SubjectTeacherDetailSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return SubjectTeacherCreateSerializer
        return SubjectTeacherListSerializer

    def get_queryset(self):
        from .models import SubjectTeacher

        queryset = scope_by_organization(SubjectTeacher.objects.select_related(
            'section', 'section__grade', 'subject', 'teacher', 'teacher__user',
            'academic_year', 'assigned_by'
        ).all(), self.request, self.tenant_lookup)

        # Apply filters
        academic_year_id = self.request.query_params.get('academic_year', None)
        section_id = self.request.query_params.get('section', None)
        grade_id = self.request.query_params.get('grade', None)
        subject_id = self.request.query_params.get('subject', None)
        teacher_id = self.request.query_params.get('teacher', None)
        is_active = self.request.query_params.get('is_active', None)

        if academic_year_id:
            queryset = queryset.filter(academic_year_id=academic_year_id)
        if section_id:
            queryset = queryset.filter(section_id=section_id)
        if grade_id:
            queryset = queryset.filter(section__grade_id=grade_id)
        if subject_id:
            queryset = queryset.filter(subject_id=subject_id)
        if teacher_id:
            queryset = queryset.filter(teacher_id=teacher_id)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('section__grade__display_order', 'section__name', 'subject__name')

    @action(detail=False, methods=['get'], url_path='by-teacher')
    def by_teacher(self, request):
        """
        Group subject assignments by teacher (teacher's schedule view).

        Query params:
        - academic_year: Academic year ID (optional, defaults to current)
        - teacher: Teacher ID (optional, to filter specific teacher)

        Returns:
        {
            "academic_year": "<uuid>",
            "teachers": [
                {
                    "teacher_id": "<uuid>",
                    "teacher_name": "John Doe",
                    "total_assignments": 5,
                    "total_periods": 25,
                    "subjects": [
                        {
                            "assignment_id": "<uuid>",
                            "subject_name": "Mathematics",
                            "section_name": "5A",
                            "periods_per_week": 5
                        },
                        ...
                    ]
                },
                ...
            ]
        }
        """
        from .models import SubjectTeacher, AcademicYear
        from .serializers import get_current_academic_year
        from collections import defaultdict

        academic_year_id = request.query_params.get('academic_year')
        teacher_id = request.query_params.get('teacher')

        if not academic_year_id:
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            academic_year_id = academic_year.id
        else:
            try:
                academic_year = AcademicYear.objects.get(id=academic_year_id)
            except AcademicYear.DoesNotExist:
                return Response(
                    {'error': 'Academic year not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get all subject assignments for this academic year
        queryset = SubjectTeacher.objects.filter(
            academic_year=academic_year,
            is_active=True
        ).select_related('teacher', 'teacher__user', 'subject', 'section', 'section__grade')

        if teacher_id:
            queryset = queryset.filter(teacher_id=teacher_id)

        # Group by teacher
        teacher_assignments = defaultdict(list)
        for assignment in queryset:
            teacher_assignments[assignment.teacher].append(assignment)

        # Build result
        result = []
        for teacher, assignments in teacher_assignments.items():
            total_periods = sum(
                assignment.periods_per_week or 0
                for assignment in assignments
            )

            teacher_data = {
                'teacher_id': str(teacher.id),
                'teacher_name': teacher.full_name,
                'teacher_email': teacher.user.email if teacher.user else None,
                'total_assignments': len(assignments),
                'total_periods': total_periods,
                'subjects': [{
                    'assignment_id': str(assignment.id),
                    'subject_id': str(assignment.subject.id),
                    'subject_name': assignment.subject.name,
                    'subject_code': assignment.subject.code,
                    'section_id': str(assignment.section.id),
                    'section_name': assignment.section.name,
                    'section_full_name': assignment.section.full_name,
                    'grade_number': assignment.section.grade.number,
                    'periods_per_week': assignment.periods_per_week,
                } for assignment in sorted(assignments, key=lambda a: (a.section.grade.display_order, a.section.name, a.subject.name))]
            }

            result.append(teacher_data)

        # Sort teachers by name
        result.sort(key=lambda t: t['teacher_name'])

        return Response({
            'academic_year_id': str(academic_year.id),
            'academic_year_name': academic_year.name,
            'count': len(result),
            'teachers': result
        })

    @action(detail=False, methods=['get'], url_path='by-subject')
    def by_subject(self, request):
        """
        Group subject assignments by subject across sections.

        Query params:
        - academic_year: Academic year ID (optional, defaults to current)
        - subject: Subject ID (optional, to filter specific subject)

        Returns:
        {
            "academic_year": "<uuid>",
            "subjects": [
                {
                    "subject_id": "<uuid>",
                    "subject_name": "Mathematics",
                    "subject_code": "MATH",
                    "total_sections": 3,
                    "sections": [
                        {
                            "assignment_id": "<uuid>",
                            "section_name": "5A",
                            "teacher_name": "John Doe",
                            "periods_per_week": 5
                        },
                        ...
                    ]
                },
                ...
            ]
        }
        """
        from .models import SubjectTeacher, AcademicYear
        from .serializers import get_current_academic_year
        from collections import defaultdict

        academic_year_id = request.query_params.get('academic_year')
        subject_id = request.query_params.get('subject')

        if not academic_year_id:
            academic_year = get_current_academic_year(getattr(request, 'organization', None))
            academic_year_id = academic_year.id
        else:
            try:
                academic_year = AcademicYear.objects.get(id=academic_year_id)
            except AcademicYear.DoesNotExist:
                return Response(
                    {'error': 'Academic year not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get all subject assignments for this academic year
        queryset = SubjectTeacher.objects.filter(
            academic_year=academic_year,
            is_active=True
        ).select_related('subject', 'section', 'section__grade', 'teacher', 'teacher__user')

        if subject_id:
            queryset = queryset.filter(subject_id=subject_id)

        # Group by subject
        subject_assignments = defaultdict(list)
        for assignment in queryset:
            subject_assignments[assignment.subject].append(assignment)

        # Build result
        result = []
        for subject, assignments in subject_assignments.items():
            subject_data = {
                'subject_id': str(subject.id),
                'subject_name': subject.name,
                'subject_code': subject.code,
                'total_sections': len(assignments),
                'sections': [{
                    'assignment_id': str(assignment.id),
                    'section_id': str(assignment.section.id),
                    'section_name': assignment.section.name,
                    'section_full_name': assignment.section.full_name,
                    'grade_number': assignment.section.grade.number,
                    'teacher_id': str(assignment.teacher.id),
                    'teacher_name': assignment.teacher.full_name,
                    'teacher_email': assignment.teacher.user.email if assignment.teacher.user else None,
                    'periods_per_week': assignment.periods_per_week,
                } for assignment in sorted(assignments, key=lambda a: (a.section.grade.display_order, a.section.name))]
            }

            result.append(subject_data)

        # Sort subjects by name
        result.sort(key=lambda s: s['subject_name'])

        return Response({
            'academic_year_id': str(academic_year.id),
            'academic_year_name': academic_year.name,
            'count': len(result),
            'subjects': result
        })

    @action(detail=True, methods=['post'], url_path='toggle-active')
    def toggle_active(self, request, pk=None):
        """
        Toggle the is_active status of a subject teacher assignment.

        Returns:
        {
            "assignment_id": "<uuid>",
            "is_active": true,
            "message": "Assignment activated"
        }
        """
        assignment = self.get_object()

        # Toggle is_active
        assignment.is_active = not assignment.is_active
        assignment.save(update_fields=['is_active', 'updated_at'])

        status_message = "activated" if assignment.is_active else "deactivated"

        return Response({
            'assignment_id': str(assignment.id),
            'is_active': assignment.is_active,
            'message': f'Assignment {status_message} successfully'
        })


# =============================================================================
# ROOM LAYOUT & SEATING ARRANGEMENT VIEWSETS
# =============================================================================

class RoomLayoutViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing room layout templates.

    Provides CRUD operations plus:
    - duplicate: Clone an existing layout

    Room layouts are reusable templates not tied to specific sections.
    """
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'rows', 'columns', 'created_at']

    def get_queryset(self):
        queryset = scope_by_organization(RoomLayout.objects.all(), self.request)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        return queryset.order_by('name')

    def get_serializer_class(self):
        if self.action == 'list':
            return RoomLayoutListSerializer
        return RoomLayoutDetailSerializer

    def get_permissions(self):
        writes = ['create', 'update', 'partial_update', 'destroy', 'duplicate']
        self.permission_classes = [IsAdminOrStaff] if self.action in writes else [IsAuthenticated]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        """Prevent deletion if layout is assigned to any section."""
        instance = self.get_object()
        if instance.sections.exists():
            section_names = ", ".join(
                str(s) for s in instance.sections.all()[:5]
            )
            return Response(
                {'error': f'Cannot delete layout. It is used by sections: {section_names}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='duplicate')
    def duplicate(self, request, pk=None):
        """
        Clone an existing room layout with all its desks.

        Returns the new layout.
        """
        original = self.get_object()
        new_name = request.data.get('name', f"{original.name} (Copy)")

        with transaction.atomic():
            new_layout = RoomLayout.all_objects.create(
                organization=original.organization,
                name=new_name,
                rows=original.rows,
                columns=original.columns,
                description=original.description,
                is_active=True,
            )
            desks = []
            for desk in original.desks.all():
                desks.append(Desk(
                    room_layout=new_layout,
                    row=desk.row,
                    column=desk.column,
                    capacity=desk.capacity,
                    is_active=desk.is_active,
                    label=desk.label,
                ))
            Desk.objects.bulk_create(desks)

        serializer = RoomLayoutDetailSerializer(new_layout)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class SeatingAssignmentViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing seating assignments.

    Custom actions:
    - auto-assign: Auto-assign students to desks by roll number order
    - swap: Swap two students' seats
    - clear: Remove all seating assignments for a section
    """
    serializer_class = SeatingAssignmentSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['desk__row', 'desk__column', 'position']
    tenant_lookup = 'section__academic_year__organization'
    permission_classes = [IsAuthenticated]

    def _scoped_desk(self, desk_id):
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            return scope_by_organization(
                Desk.objects.select_related('room_layout'), self.request, 'room_layout__organization'
            ).filter(id=desk_id).first()
        except (DjangoValidationError, ValueError):
            return None

    def _scoped_assignment(self, assignment_id):
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            return self.get_queryset().filter(id=assignment_id).first()
        except (DjangoValidationError, ValueError):
            return None

    @staticmethod
    def _parse_position(raw):
        try:
            return int(raw), None
        except (TypeError, ValueError):
            return None, Response({'error': 'position must be an integer'}, status=status.HTTP_400_BAD_REQUEST)

    def _check_payload_school(self, serializer):
        data = serializer.validated_data
        ensure_same_organization(self.request, data.get('section'), attr='academic_year.organization_id')
        ensure_same_organization(self.request, data.get('student'))
        ensure_same_organization(self.request, data.get('desk'), attr='room_layout.organization_id')

    def perform_create(self, serializer):
        self._check_payload_school(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._check_payload_school(serializer)
        super().perform_update(serializer)

    def get_queryset(self):
        queryset = SeatingAssignment.objects.select_related(
            'student', 'desk', 'section'
        ).all()
        queryset = scope_by_organization(queryset, self.request, self.tenant_lookup)

        section_id = self.request.query_params.get('section')
        if section_id:
            queryset = queryset.filter(section_id=section_id)

        return queryset.order_by('desk__row', 'desk__column', 'position')

    def get_permissions(self):
        writes = ['create', 'update', 'partial_update', 'destroy',
                  'auto_assign', 'swap', 'clear', 'assign', 'unassign', 'move']
        self.permission_classes = [IsAdminOrStaff] if self.action in writes else [IsAuthenticated]
        return super().get_permissions()

    @action(detail=False, methods=['post'], url_path='auto-assign')
    def auto_assign(self, request):
        """
        Auto-assign students to desks with optional constraint-based rules.

        Request body:
        {
            "section_id": "<uuid>",
            "constraints": {                       // optional
                "gender_mode": "none",             // none|same_gender_desk|gender_columns|alternating_rows
                "gender_priority": "female_first", // female_first|male_first
                "sort_by": "roll_number"           // roll_number|alphabetical|random
            }
        }
        """
        from .seating_engine import SeatingEngine, StudentData, DeskData

        section_id = request.data.get('section_id')
        if not section_id:
            return Response(
                {'error': 'section_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _scoped_section(request, section_id)
        if section is None:
            return Response(
                {'error': 'Section not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if not section.room_layout:
            return Response(
                {'error': 'Section does not have a room layout assigned'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Convert ORM objects to DTOs
        desks_qs = section.room_layout.desks.filter(
            is_active=True
        ).order_by('row', 'column')

        students_qs = section.students.filter(status='active')

        students_data = [
            StudentData(
                id=str(s.id),
                roll_number=s.roll_number or '',
                first_name=s.first_name,
                last_name=s.last_name,
                gender=s.gender or 'other',
            )
            for s in students_qs
        ]

        desks_data = [
            DeskData(
                id=str(d.id),
                row=d.row,
                column=d.column,
                capacity=d.capacity,
            )
            for d in desks_qs
        ]

        # Parse optional constraints
        constraints = request.data.get('constraints') or {}

        # Run engine
        engine = SeatingEngine(students_data, desks_data, constraints)
        errors = engine.validate()
        if errors:
            return Response(
                {'error': 'Invalid constraints', 'details': errors},
                status=status.HTTP_400_BAD_REQUEST
            )

        result = engine.run()

        # Build lookup maps for ORM persistence
        student_map = {str(s.id): s for s in students_qs}
        desk_map = {str(d.id): d for d in desks_qs}

        with transaction.atomic():
            # Clear existing assignments
            SeatingAssignment.objects.filter(section=section).delete()

            orm_assignments = []
            for a in result.assignments:
                orm_assignments.append(SeatingAssignment(
                    section=section,
                    desk=desk_map[a.desk_id],
                    student=student_map[a.student_id],
                    position=a.position,
                ))

            SeatingAssignment.objects.bulk_create(orm_assignments)

        # Build unassigned student list
        unassigned_students = [student_map[sid] for sid in result.unassigned]

        def get_student_photo_url(student):
            photo = student.photos.filter(is_current=True, status='approved').first()
            if photo and photo.image:
                return sign_file_url(request, photo.image)
            return None

        return Response({
            'message': f'Auto-assigned {len(result.assignments)} students to desks',
            'assigned_count': len(result.assignments),
            'unassigned_count': len(result.unassigned),
            'assignments': SeatingAssignmentSerializer(
                SeatingAssignment.objects.filter(section=section).select_related('student', 'desk'),
                many=True,
                context={'request': request}
            ).data,
            'unassigned_students': [{
                'id': str(s.id),
                'first_name': s.first_name,
                'last_name': s.last_name,
                'roll_number': s.roll_number,
                'gender': s.gender,
                'photo_url': get_student_photo_url(s),
            } for s in unassigned_students],
            'constraints_applied': result.constraints_applied,
            'warnings': result.warnings,
        })

    @action(detail=False, methods=['post'], url_path='swap')
    def swap(self, request):
        """
        Swap two students' seating assignments.

        Request body: { "assignment_id_1": "<uuid>", "assignment_id_2": "<uuid>" }
        """
        id1 = request.data.get('assignment_id_1')
        id2 = request.data.get('assignment_id_2')

        if not id1 or not id2:
            return Response(
                {'error': 'Both assignment_id_1 and assignment_id_2 are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        a1 = self._scoped_assignment(id1)
        a2 = self._scoped_assignment(id2)
        if a1 is None or a2 is None:
            return Response(
                {'error': 'One or both assignments not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if a1.section_id != a2.section_id:
            return Response(
                {'error': 'Both assignments must belong to the same section'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            # Swap students using delete+recreate to avoid unique constraint
            # issues with sequential saves (section+student uniqueness)
            student1 = a1.student
            student2 = a2.student
            desk1, pos1 = a1.desk, a1.position
            desk2, pos2 = a2.desk, a2.position

            # Delete both then recreate with swapped students
            a1_id, a2_id = a1.id, a2.id
            SeatingAssignment.objects.filter(id__in=[a1_id, a2_id]).delete()

            a1 = SeatingAssignment.objects.create(
                id=a1_id, section=a1.section, desk=desk1,
                student=student2, position=pos1,
            )
            a2 = SeatingAssignment.objects.create(
                id=a2_id, section=a2.section, desk=desk2,
                student=student1, position=pos2,
            )

        return Response({
            'message': 'Seats swapped successfully',
            'assignment_1': SeatingAssignmentSerializer(a1, context={'request': request}).data,
            'assignment_2': SeatingAssignmentSerializer(a2, context={'request': request}).data,
        })

    @action(detail=False, methods=['post'], url_path='clear')
    def clear(self, request):
        """
        Clear all seating assignments for a section.

        Request body: { "section_id": "<uuid>" }
        """
        section_id = request.data.get('section_id')
        if not section_id:
            return Response(
                {'error': 'section_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _scoped_section(request, section_id)
        if section is None:
            return Response(
                {'error': 'Section not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        count, _ = SeatingAssignment.objects.filter(section=section).delete()

        return Response({
            'message': f'Cleared {count} seating assignments',
            'count': count,
        })

    @action(detail=False, methods=['post'], url_path='assign')
    def assign(self, request):
        """
        Assign a single student to a specific desk and position.

        Request body: {
            "section_id": "<uuid>",
            "student_id": "<uuid>",
            "desk_id": "<uuid>",
            "position": 1  (1-based)
        }
        """
        section_id = request.data.get('section_id')
        student_id = request.data.get('student_id')
        desk_id = request.data.get('desk_id')
        position = request.data.get('position')

        if not all([section_id, student_id, desk_id, position]):
            return Response(
                {'error': 'section_id, student_id, desk_id, and position are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _scoped_section(request, section_id)
        if section is None:
            return Response({'error': 'Section not found'}, status=status.HTTP_404_NOT_FOUND)

        desk = self._scoped_desk(desk_id)
        if desk is None:
            return Response({'error': 'Desk not found'}, status=status.HTTP_404_NOT_FOUND)

        if section.room_layout_id != desk.room_layout_id:
            return Response({'error': "Desk does not belong to this section's room layout"},
                            status=status.HTTP_400_BAD_REQUEST)

        if not desk.is_active:
            return Response({'error': 'Cannot assign to an inactive desk (aisle)'}, status=status.HTTP_400_BAD_REQUEST)

        student = scope_by_organization(Student.objects.all(), request).filter(id=student_id).first()
        if student is None:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)
        if student.current_section_id != section.id:
            return Response({'error': 'Student does not belong to this section'},
                            status=status.HTTP_400_BAD_REQUEST)

        position, error = self._parse_position(position)
        if error:
            return error
        if position < 1 or position > desk.capacity:
            return Response(
                {'error': f'Position must be between 1 and {desk.capacity}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if position is already occupied
        existing = SeatingAssignment.objects.filter(
            section=section, desk=desk, position=position
        ).first()
        if existing:
            return Response(
                {'error': f'Position {position} at this desk is already occupied'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if student already has a seat in this section
        existing_student = SeatingAssignment.objects.filter(
            section=section, student_id=student_id
        ).first()
        if existing_student:
            return Response(
                {'error': 'Student already has a seat assignment in this section'},
                status=status.HTTP_400_BAD_REQUEST
            )

        assignment = SeatingAssignment.objects.create(
            section=section,
            desk=desk,
            student=student,
            position=position,
        )

        return Response({
            'message': 'Student assigned to seat',
            'assignment': SeatingAssignmentSerializer(assignment, context={'request': request}).data,
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='unassign')
    def unassign(self, request):
        """
        Remove a single student's seating assignment.

        Request body: { "assignment_id": "<uuid>" }
        """
        assignment_id = request.data.get('assignment_id')
        if not assignment_id:
            return Response(
                {'error': 'assignment_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        assignment = self._scoped_assignment(assignment_id)
        if assignment is None:
            return Response(
                {'error': 'Assignment not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        student_name = f'{assignment.student.first_name} {assignment.student.last_name}'
        assignment.delete()

        return Response({
            'message': f'{student_name} has been unassigned',
        })

    @action(detail=False, methods=['post'], url_path='move')
    def move(self, request):
        """
        Move a student to a different desk/position (removes old, creates new).

        Request body: {
            "assignment_id": "<uuid>",
            "desk_id": "<uuid>",
            "position": 1
        }
        """
        assignment_id = request.data.get('assignment_id')
        desk_id = request.data.get('desk_id')
        position = request.data.get('position')

        if not all([assignment_id, desk_id, position]):
            return Response(
                {'error': 'assignment_id, desk_id, and position are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        assignment = self._scoped_assignment(assignment_id)
        if assignment is None:
            return Response({'error': 'Assignment not found'}, status=status.HTTP_404_NOT_FOUND)

        desk = self._scoped_desk(desk_id)
        if desk is None:
            return Response({'error': 'Desk not found'}, status=status.HTTP_404_NOT_FOUND)

        if assignment.section.room_layout_id != desk.room_layout_id:
            return Response({'error': "Desk does not belong to this section's room layout"},
                            status=status.HTTP_400_BAD_REQUEST)

        if not desk.is_active:
            return Response({'error': 'Cannot move to an inactive desk'}, status=status.HTTP_400_BAD_REQUEST)

        position, error = self._parse_position(position)
        if error:
            return error
        if position < 1 or position > desk.capacity:
            return Response(
                {'error': f'Position must be between 1 and {desk.capacity}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if target position is already occupied (but not by the same student)
        existing = SeatingAssignment.objects.filter(
            section=assignment.section, desk=desk, position=position
        ).exclude(id=assignment.id).first()
        if existing:
            return Response(
                {'error': f'Position {position} at this desk is already occupied'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            assignment.desk = desk
            assignment.position = position
            assignment.save(update_fields=['desk', 'position', 'updated_at'])

        return Response({
            'message': 'Student moved successfully',
            'assignment': SeatingAssignmentSerializer(assignment, context={'request': request}).data,
        })


# =============================================================================
# PARENT DASHBOARD ANALYTICS
# =============================================================================

def parent_children_for_request(request, user):
    """Active children linked to the parent user (same school only)."""
    organization = getattr(request, 'organization', None)
    if organization is None:
        return Student.objects.none()
    try:
        profile = user.profile
    except Exception:
        return Student.objects.none()

    from .models_safety import relationship_active_q
    parent = Parent.all_objects.filter(
        user_profile=profile, organization=organization, deleted_at__isnull=True
    ).first()
    if parent is None:
        # Fallback for a Parent row that has no login yet: match on the account's
        # e-mail / phone, but never on blank values and never another login's row.
        match = Q()
        if user.email:
            match |= Q(email__iexact=user.email)
        if profile.phone:
            match |= Q(phone=profile.phone)
        if not match:
            return Student.objects.none()
        candidates = Parent.all_objects.filter(
            match, organization=organization, user_profile__isnull=True, is_active=True,
            deleted_at__isnull=True,
        )
        parents_q = Q(parent__in=candidates)
    else:
        parents_q = Q(parent=parent)
    # Only relationships that are not ended and still have portal access.
    links = StudentParent.objects.filter(
        relationship_active_q(), parents_q, portal_access=True,
    ).values('student_id')
    return Student.all_objects.filter(
        pk__in=links, status='active', organization=organization, deleted_at__isnull=True,
    )


class ParentDashboardViewSet(TenantScopedViewSetMixin, viewsets.ViewSet):
    """
    Parent Dashboard Analytics ViewSet

    Provides endpoints for parents to view their children's academic performance,
    attendance, and other relevant information.

    Requirements (FR49-FR52):
    - FR49: Parents view child attendance trends
    - FR50: Parents view academic performance (marks, grades)
    - FR51: Compare performance across subjects
    - FR52: View fee payment status and history

    Only parents may use it, and only for children linked to their own Parent record.
    """
    permission_classes = [IsParent]

    def _get_parent_children(self, user):
        """Get all active children linked to the parent user (same school only)"""
        return parent_children_for_request(self.request, user)

    @action(detail=False, methods=['get'])
    def my_children(self, request):
        """
        Get list of children associated with the parent

        GET /api/academics/parent-dashboard/my_children/
        """
        children = self._get_parent_children(request.user)

        children_data = []
        for child in children:
            children_data.append({
                'id': str(child.id),
                'name': f"{child.first_name} {child.last_name}",
                'admission_number': child.admission_number,
                'section': child.current_section.full_name if child.current_section else None,
                'grade': child.current_section.grade.name if child.current_section and child.current_section.grade else None,
                'photo_url': sign_file_url(None, child.photo) if child.photo else None,
                'status': child.status,
            })

        return Response({
            'children': children_data,
            'count': len(children_data)
        })

    @action(detail=False, methods=['get'], url_path='attendance/(?P<student_id>[^/.]+)')
    def attendance_summary(self, request, student_id=None):
        """
        Get attendance summary for a child

        GET /api/academics/parent-dashboard/attendance/<student_id>/
        Query params: ?academic_year=<uuid>&month=<1-12>
        """
        children = self._get_parent_children(request.user)
        if not children.filter(id=student_id).exists():
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        academic_year_id = request.query_params.get('academic_year')
        month = request.query_params.get('month')

        # Get current academic year if not provided
        if not academic_year_id:
            current_year = AcademicYear.objects.filter(is_current=True).first()
            if current_year:
                academic_year_id = str(current_year.id)

        attendance_qs = Attendance.objects.filter(student=student)
        if academic_year_id:
            attendance_qs = attendance_qs.filter(academic_year_id=academic_year_id)
        if month:
            attendance_qs = attendance_qs.filter(date__month=int(month))

        # One derived status per day (daily record, or the day's periods rolled up)
        days = attendance_modes.day_objects(attendance_qs, student.organization)
        c = attendance_modes.count_statuses(days)
        total = len(days)
        present, absent, late, excused = c['present'], c['absent'], c['late'], c['excused']

        attendance_percentage = (present / total * 100) if total > 0 else 0

        # Monthly trend
        monthly_trend = []
        by_month = defaultdict(list)
        for d in days:
            by_month[d.date.month].append(d)
        for m in sorted(by_month):
            mc = attendance_modes.count_statuses(by_month[m])
            m_total = len(by_month[m])
            monthly_trend.append({
                'month': m,
                'total': m_total,
                'present': mc['present'],
                'absent': mc['absent'],
                'percentage': round(mc['present'] / m_total * 100, 2) if m_total > 0 else 0
            })

        # Recent absences
        recent_days = [d for d in sorted(days, key=lambda d: d.date, reverse=True) if d.status == 'absent'][:10]
        raw = {}
        for a in attendance_qs.filter(date__in=[d.date for d in recent_days], status='absent').select_related('session'):
            raw.setdefault(a.date, a)
        absences_list = [
            {
                'date': d.date.isoformat(),
                'session_type': (raw[d.date].session.code if d.date in raw and raw[d.date].session else ""),
                'remarks': (raw[d.date].remarks if d.date in raw else '') or ''
            }
            for d in recent_days
        ]

        # Per-day records (used by the parent attendance calendar)
        year = request.query_params.get('year')
        calendar_days = [d for d in days if not year or d.date.year == int(year)]
        daily_records = [
            {'date': d.date.isoformat(), 'status': d.status}
            for d in calendar_days[:400]
        ] if month else []

        return Response({
            'student_id': str(student.id),
            'student_name': f"{student.first_name} {student.last_name}",
            'mode': attendance_modes.get_mode(student.organization),
            'records': daily_records,
            'summary': {
                'total_days': total,
                'present': present,
                'absent': absent,
                'late': late,
                'excused': excused,
                'attendance_percentage': round(attendance_percentage, 2)
            },
            'monthly_trend': monthly_trend,
            'recent_absences': absences_list
        })

    @action(detail=False, methods=['get'], url_path='library/(?P<student_id>[^/.]+)')
    def library_issues(self, request, student_id=None):
        """
        Active library issues for a child

        GET /api/academics/parent-dashboard/library/<student_id>/
        """
        children = self._get_parent_children(request.user)
        student = children.filter(id=student_id).select_related('user_profile__user').first()
        if student is None:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        from library.models import BookIssue
        from library.serializers import BookIssueSerializer

        borrower = student.user_profile.user if student.user_profile else None
        issues = BookIssue.objects.none()
        if borrower:
            issues = BookIssue.objects.filter(
                borrower=borrower, returned_date__isnull=True
            ).select_related('book_copy__book', 'borrower', 'issued_by').order_by('due_date')
        return Response({
            'results': BookIssueSerializer(issues, many=True, context={'request': request}).data,
            'has_library_account': borrower is not None,
        })

    @action(detail=False, methods=['get'], url_path='academics/(?P<student_id>[^/.]+)')
    def academic_performance(self, request, student_id=None):
        """
        Get academic performance for a child

        GET /api/academics/parent-dashboard/academics/<student_id>/
        Query params: ?academic_year=<uuid>&exam_type=<uuid>
        """
        children = self._get_parent_children(request.user)
        if not children.filter(id=student_id).exists():
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        academic_year_id = request.query_params.get('academic_year')
        exam_type_id = request.query_params.get('exam_type')

        # Parents only see marks of exams that have been published
        marks_qs = StudentMark.objects.filter(student=student, exam__is_published=True).select_related(
            'exam', 'exam__subject', 'exam__exam_type'
        )

        if academic_year_id:
            marks_qs = marks_qs.filter(exam__academic_year_id=academic_year_id)
        if exam_type_id:
            marks_qs = marks_qs.filter(exam__exam_type_id=exam_type_id)

        # Overall statistics
        overall_stats = marks_qs.filter(marks_obtained__isnull=False).aggregate(
            average=Avg('percentage'),
            highest=Max('percentage'),
            lowest=Min('percentage'),
            total_exams=Count('id')
        )

        # Subject-wise performance
        subject_performance = []
        subject_stats = marks_qs.filter(marks_obtained__isnull=False).values(
            'exam__subject__id', 'exam__subject__name'
        ).annotate(
            average=Avg('percentage'),
            highest=Max('percentage'),
            lowest=Min('percentage'),
            total=Count('id')
        ).order_by('-average')

        for stat in subject_stats:
            subject_performance.append({
                'subject_id': str(stat['exam__subject__id']),
                'subject_name': stat['exam__subject__name'],
                'average': round(stat['average'] or 0, 2),
                'highest': round(stat['highest'] or 0, 2),
                'lowest': round(stat['lowest'] or 0, 2),
                'exams_taken': stat['total']
            })

        # Exam-wise results
        exam_results = []
        for mark in marks_qs.order_by('-exam__exam_date', 'exam__subject__name'):
            exam_results.append({
                'exam_id': str(mark.exam.id),
                'exam_name': mark.exam.name,
                'exam_type': mark.exam.exam_type.name,
                'subject': mark.exam.subject.name,
                'date': mark.exam.exam_date.isoformat() if mark.exam.exam_date else None,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained is not None else None,
                'max_marks': float(mark.exam.max_marks),
                'percentage': float(mark.percentage) if mark.percentage else None,
                'grade': mark.grade,
                'is_absent': mark.is_absent,
                'remarks': mark.remarks or ''
            })

        # Grade distribution
        grade_distribution = marks_qs.filter(grade__isnull=False).values('grade').annotate(
            count=Count('id')
        ).order_by('grade')

        return Response({
            'student_id': str(student.id),
            'student_name': f"{student.first_name} {student.last_name}",
            'overall': {
                'average_percentage': round(overall_stats['average'] or 0, 2),
                'highest_percentage': round(overall_stats['highest'] or 0, 2),
                'lowest_percentage': round(overall_stats['lowest'] or 0, 2),
                'total_exams': overall_stats['total_exams']
            },
            'subject_performance': subject_performance,
            'exam_results': exam_results,
            'grade_distribution': list(grade_distribution)
        })

    @action(detail=False, methods=['get'], url_path='fees/(?P<student_id>[^/.]+)')
    def fee_summary(self, request, student_id=None):
        """
        Get fee payment summary for a child

        GET /api/academics/parent-dashboard/fees/<student_id>/
        Query params: ?academic_year=<uuid>
        """
        children = self._get_parent_children(request.user)
        if not children.filter(id=student_id).exists():
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        academic_year_id = request.query_params.get('academic_year')

        # Import fees models dynamically to avoid circular imports
        try:
            from fees.models import StudentFee, FeePayment

            fees_qs = StudentFee.objects.filter(student=student)
            if academic_year_id:
                fees_qs = fees_qs.filter(academic_year_id=academic_year_id)

            # Calculate totals
            total_fees = sum(f.final_amount for f in fees_qs)
            total_paid = sum(f.paid_amount for f in fees_qs)
            total_pending = sum(f.amount_due for f in fees_qs)  # includes any late fee

            # Fee breakdown
            fee_breakdown = []
            for fee in fees_qs.select_related('fee_structure__fee_type'):
                fee_breakdown.append({
                    'id': str(fee.id),
                    'fee_type': fee.fee_structure.fee_type.name if fee.fee_structure else 'Unknown',
                    'amount_due': float(fee.final_amount),
                    'amount_paid': float(fee.paid_amount),
                    'late_fee_amount': float(fee.late_fee_amount),
                    'balance': float(fee.amount_due),
                    'status': fee.status,
                    'due_date': fee.due_date.isoformat() if fee.due_date else None
                })

            # Recent payments
            payments = FeePayment.objects.filter(student_fee__student=student).order_by('-payment_date')[:10]
            recent_payments = [
                {
                    'id': str(p.id),
                    'amount': float(p.amount),
                    'payment_date': p.payment_date.isoformat(),
                    'payment_method': p.payment_method,
                    'receipt_number': p.receipt_number
                }
                for p in payments
            ]

            return Response({
                'student_id': str(student.id),
                'student_name': f"{student.first_name} {student.last_name}",
                'summary': {
                    'total_fees': float(total_fees),
                    'total_paid': float(total_paid),
                    'total_pending': float(total_pending),
                    'payment_percentage': round(total_paid / total_fees * 100, 2) if total_fees > 0 else 100
                },
                'fee_breakdown': fee_breakdown,
                'recent_payments': recent_payments
            })

        except ImportError:
            return Response({
                'student_id': str(student.id),
                'student_name': f"{student.first_name} {student.last_name}",
                'summary': {
                    'total_fees': 0,
                    'total_paid': 0,
                    'total_pending': 0,
                    'payment_percentage': 100
                },
                'fee_breakdown': [],
                'recent_payments': [],
                'message': 'Fee module not available'
            })

    # ------------------------------------------------------------------
    # Documents (PDF downloads for parents)
    # ------------------------------------------------------------------
    def _linked_child_or_none(self, request, student_id):
        """The requester's own linked child, or None (never another parent's)."""
        import uuid as _uuid
        try:
            _uuid.UUID(str(student_id))
        except ValueError:
            return None
        return self._get_parent_children(request.user).filter(id=student_id).select_related(
            'current_section__grade').first()

    @staticmethod
    def _pdf_response(content, filename):
        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=False, methods=['get'], url_path='documents/(?P<student_id>[^/.]+)')
    def documents(self, request, student_id=None):
        """
        List a child's downloadable PDFs.

        GET /api/academics/parent-dashboard/documents/<student_id>/
        """
        student = self._linked_child_or_none(request, student_id)
        if student is None:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        from reports.models import ReportCard
        from student_certificates.models import Certificate
        from id_cards.models import IDCard
        from fees.models import FeePayment

        base = f'/academics/parent-dashboard/documents/{student.id}'
        report_cards = ReportCard.objects.filter(
            student=student, is_published=True
        ).select_related('academic_year').order_by('-generated_at')
        certificates = Certificate.objects.filter(
            student=student, is_valid=True
        ).select_related('template').order_by('-issued_date')
        card = IDCard.all_objects.filter(
            student=student, organization=student.organization, status__in=IDCard.ACTIVE_STATUSES
        ).first()
        payments = FeePayment.objects.filter(student_fee__student=student).order_by('-payment_date', '-created_at')

        return Response({
            'report_cards': [{
                'id': str(rc.id),
                'term': rc.term,
                'academic_year': rc.academic_year.name if rc.academic_year else None,
                'download_path': f'{base}/report-card/{rc.id}/pdf/',
            } for rc in report_cards],
            'certificates': [{
                'id': str(c.id),
                'title': c.template.name if c.template else c.certificate_number,
                'issued_date': c.issued_date.isoformat() if c.issued_date else None,
                'download_path': f'{base}/certificate/{c.id}/pdf/',
            } for c in certificates],
            'id_card': {
                'card_number': card.card_number,
                'status': card.status,
                'download_path': f'{base}/id-card/pdf/',
            } if card else None,
            'receipts': [{
                'payment_id': str(p.id),
                'receipt_number': p.receipt_number,
                'amount': str(p.amount),
                'payment_date': p.payment_date.isoformat(),
                'download_path': f'/fees/payments/{p.id}/receipt_pdf/',
            } for p in payments],
        })

    @action(detail=False, methods=['get'],
            url_path='documents/(?P<student_id>[^/.]+)/report-card/(?P<document_id>[^/.]+)/pdf')
    def document_report_card_pdf(self, request, student_id=None, document_id=None):
        student = self._linked_child_or_none(request, student_id)
        if student is None:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)
        from reports.models import ReportCard
        from reports.pdf_generator import ReportCardPDFGenerator
        import uuid as _uuid
        try:
            _uuid.UUID(str(document_id))
        except ValueError:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        report_card = ReportCard.objects.filter(id=document_id, student=student, is_published=True).first()
        if report_card is None:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        if not report_card.pdf_file:
            report_card.pdf_file = ReportCardPDFGenerator(report_card, report_card.template).generate()
            report_card.save()
        report_card.pdf_file.open('rb')
        try:
            pdf_bytes = report_card.pdf_file.read()
        finally:
            report_card.pdf_file.close()
        filename = f"report_card_{student.admission_number}_{report_card.term}.pdf".replace(' ', '_').replace('/', '_')
        return self._pdf_response(pdf_bytes, filename)

    @action(detail=False, methods=['get'],
            url_path='documents/(?P<student_id>[^/.]+)/certificate/(?P<document_id>[^/.]+)/pdf')
    def document_certificate_pdf(self, request, student_id=None, document_id=None):
        student = self._linked_child_or_none(request, student_id)
        if student is None:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)
        from student_certificates.models import Certificate
        from student_certificates.pdf_generator import generate_certificate_pdf
        from django.core.files.base import ContentFile
        import uuid as _uuid
        try:
            _uuid.UUID(str(document_id))
        except ValueError:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        certificate = Certificate.objects.filter(id=document_id, student=student, is_valid=True).first()
        if certificate is None:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        if not certificate.pdf_file:
            certificate.pdf_file.save(
                f"{certificate.certificate_number}.pdf",
                ContentFile(generate_certificate_pdf(certificate)), save=True)
        certificate.pdf_file.open('rb')
        try:
            pdf_bytes = certificate.pdf_file.read()
        finally:
            certificate.pdf_file.close()
        return self._pdf_response(pdf_bytes, f"{certificate.certificate_number}.pdf")

    @action(detail=False, methods=['get'], url_path='documents/(?P<student_id>[^/.]+)/id-card/pdf')
    def document_id_card_pdf(self, request, student_id=None):
        student = self._linked_child_or_none(request, student_id)
        if student is None:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)
        from id_cards.models import IDCard
        from id_cards.pdf_generator import IDCardPDFGenerator
        has_card = IDCard.all_objects.filter(
            student=student, organization=student.organization, status__in=IDCard.ACTIVE_STATUSES
        ).exists()
        if not has_card:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        buffer = IDCardPDFGenerator(organization=student.organization).generate_single(student)
        return self._pdf_response(buffer.getvalue(), f"id_card_{student.admission_number}.pdf")

    @action(detail=False, methods=['get'], url_path='dashboard/(?P<student_id>[^/.]+)')
    def child_dashboard(self, request, student_id=None):
        """
        Get comprehensive dashboard data for a child

        GET /api/academics/parent-dashboard/dashboard/<student_id>/
        """
        children = self._get_parent_children(request.user)
        if not children.filter(id=student_id).exists():
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return Response({'error': 'Student not found'}, status=status.HTTP_404_NOT_FOUND)

        # Get current academic year
        current_year = AcademicYear.objects.filter(is_current=True).first()

        # Attendance summary (current month)
        from datetime import date
        current_month = date.today().month
        attendance_qs = Attendance.objects.filter(
            student=student,
            date__month=current_month
        )
        if current_year:
            attendance_qs = attendance_qs.filter(academic_year=current_year)

        attendance_days = attendance_modes.day_objects(attendance_qs, student.organization)
        attendance_total = len(attendance_days)
        attendance_present = sum(1 for d in attendance_days if d.status == 'present')
        attendance_percentage = (attendance_present / attendance_total * 100) if attendance_total > 0 else 0

        # Recent marks
        marks_qs = StudentMark.objects.filter(student=student, exam__is_published=True)
        if current_year:
            marks_qs = marks_qs.filter(exam__academic_year=current_year)

        recent_marks = marks_qs.select_related('exam', 'exam__subject').order_by('-exam__exam_date')[:5]
        recent_results = [
            {
                'exam_name': m.exam.name,
                'subject': m.exam.subject.name,
                'marks': float(m.marks_obtained) if m.marks_obtained is not None else None,
                'max_marks': float(m.exam.max_marks),
                'percentage': float(m.percentage) if m.percentage else None,
                'grade': m.grade,
                'date': m.exam.exam_date.isoformat() if m.exam.exam_date else None
            }
            for m in recent_marks
        ]

        # Overall academic average
        overall_avg = marks_qs.filter(marks_obtained__isnull=False).aggregate(avg=Avg('percentage'))

        # Pending fee amount
        pending_fees = 0
        try:
            from fees.models import StudentFee
            fees = StudentFee.objects.filter(student=student, status__in=['pending', 'partial', 'overdue'])
            if current_year:
                fees = fees.filter(academic_year=current_year)
            pending_fees = sum(f.final_amount - f.paid_amount for f in fees)
        except ImportError:
            pass

        return Response({
            'student': {
                'id': str(student.id),
                'name': f"{student.first_name} {student.last_name}",
                'admission_number': student.admission_number,
                'section': student.current_section.full_name if student.current_section else None,
                'grade': student.current_section.grade.name if student.current_section and student.current_section.grade else None,
                'photo_url': sign_file_url(None, student.photo) if student.photo else None,
            },
            'attendance': {
                'current_month_percentage': round(attendance_percentage, 2),
                'present_days': attendance_present,
                'total_days': attendance_total
            },
            'academics': {
                'overall_average': round(overall_avg['avg'] or 0, 2),
                'recent_results': recent_results
            },
            'fees': {
                'pending_amount': float(pending_fees)
            }
        })
