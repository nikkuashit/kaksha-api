"""
Fee Management Views

ViewSets for fee types, structures, discounts, student fees, and payments.
Includes reporting endpoints and bulk operations.
"""

import calendar
import logging
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction as db_transaction
from django.db.models import Sum, Count, Q, F
from django.utils import timezone
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import BasePermission, SAFE_METHODS

from accounts.permissions import (
    # Fees are run by school admins AND accountants, so these names cover both
    # (accounts.permissions.ACCOUNTANT_ROLES / IsSchoolAdminOrAccountant).
    IsSchoolAdminOrAccountant as IsSchoolAdmin, get_role, ACCOUNTANT_ROLES as ADMIN_ROLES,
    ACCOUNTANT_ROLES, _RoleOrReadOnly,
)


class IsSchoolAdminOrReadOnly(_RoleOrReadOnly):
    message = 'Only school administrators and accountants can modify this.'
    write_roles = ACCOUNTANT_ROLES

from tenants.mixins import (
    TenantScopedViewSetMixin, scope_by_organization, require_organization,
)
from academics.models import AcademicYear, Grade, Student
from .access import linked_students
from .models import (
    FeeType,
    FeeStructure,
    FeeDiscount,
    StudentFee,
    FeePayment,
    PaymentTransaction,
    FeeReminderLog,
    FeeReminderSettings,
)
from . import reminders
from .serializers import (
    FeeReminderSettingsSerializer,
    FeeReminderRunSerializer,
    FeeReminderLogSerializer,
    FeeTypeSerializer,
    FeeStructureSerializer,
    BulkFeeStructureSerializer,
    FeeDiscountSerializer,
    StudentFeeSerializer,
    GenerateFeesSerializer,
    FeePaymentSerializer,
    CollectPaymentSerializer,
    FeeSummarySerializer,
    StudentFeeSummarySerializer,
)
from .payment_gateway import razorpay_service


def _demo_payment_block(request):
    """A clear 403 for gateway actions inside the demo school; None for every real school."""
    from tenants.demo import in_demo_context, DEMO_PAYMENT_MESSAGE
    if in_demo_context(getattr(request, 'organization', None)):
        return Response({'error': DEMO_PAYMENT_MESSAGE, 'demo': True}, status=status.HTTP_403_FORBIDDEN)
    return None

logger = logging.getLogger(__name__)


class AdminOrOwnReadOnly(BasePermission):
    """Admins: everything. Parents/students: read-only (the queryset narrows
    them to their own children / themselves). Teachers and others: nothing."""
    message = 'You do not have permission to access fee data.'

    def has_permission(self, request, view):
        role = get_role(request.user)
        if role in ADMIN_ROLES:
            return True
        return role in ('parent', 'student') and request.method in SAFE_METHODS


class AdminOrOwner(BasePermission):
    """Admins, and parents/students for any method (used by the payment
    gateway; the view restricts them to their own fees)."""
    message = 'You do not have permission to access fee data.'

    def has_permission(self, request, view):
        return get_role(request.user) in ADMIN_ROLES + ('parent', 'student')


class OwnStudentScopeMixin(TenantScopedViewSetMixin):
    """Tenant scoping plus: parents/students only see rows of their own
    linked student(s). `student_lookup` is the path to the Student."""
    student_lookup = 'student'

    def get_queryset(self):
        queryset = super().get_queryset()
        if get_role(self.request.user) in ('parent', 'student'):
            queryset = queryset.filter(
                **{f'{self.student_lookup}__in': linked_students(self.request.user)}
            )
        return queryset


def accessible_student_fees(request):
    """StudentFee rows the requester may use: their school's, and for
    parents/students only their own children's."""
    fees = scope_by_organization(StudentFee.objects.all(), request, 'student__organization')
    if get_role(request.user) in ('parent', 'student'):
        fees = fees.filter(student__in=linked_students(request.user))
    return fees


def accessible_transactions(request):
    transactions = scope_by_organization(
        PaymentTransaction.objects.all(), request, 'student_fee__student__organization'
    )
    if get_role(request.user) in ('parent', 'student'):
        transactions = transactions.filter(student_fee__student__in=linked_students(request.user))
    return transactions


def _parse_amount(raw):
    """Positive 2-decimal Decimal or raise ValueError."""
    try:
        amount = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Amount must be a number')
    if not amount.is_finite():
        raise ValueError('Amount must be a number')
    if amount <= 0:
        raise ValueError('Amount must be greater than zero')
    if amount != amount.quantize(Decimal('0.01')):
        raise ValueError('Amount can have at most 2 decimal places')
    return amount


class FeeTypeViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing fee types.

    list: Get all fee types
    create: Create a new fee type
    retrieve: Get a specific fee type
    update: Update a fee type
    destroy: Delete a fee type (soft delete)
    """
    queryset = FeeType.objects.all()
    serializer_class = FeeTypeSerializer
    permission_classes = [IsSchoolAdminOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code', 'description']
    ordering_fields = ['name', 'code', 'created_at']
    ordering = ['name']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by recurring
        is_recurring = self.request.query_params.get('is_recurring')
        if is_recurring is not None:
            queryset = queryset.filter(is_recurring=is_recurring.lower() == 'true')

        # Filter by frequency
        frequency = self.request.query_params.get('frequency')
        if frequency:
            queryset = queryset.filter(frequency=frequency)

        return queryset

    def destroy(self, request, *args, **kwargs):
        """Soft delete by setting is_active to False."""
        instance = self.get_object()

        # Check if fee type has active fee structures
        if instance.fee_structures.filter(is_active=True).exists():
            return Response(
                {'error': 'Cannot delete fee type with active fee structures.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        instance.is_active = False
        instance.save()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FeeStructureViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing fee structures.

    list: Get all fee structures
    create: Create a new fee structure
    retrieve: Get a specific fee structure
    update: Update a fee structure
    destroy: Delete a fee structure
    bulk_create: Create fee structures for multiple grades at once
    """
    queryset = FeeStructure.objects.select_related(
        'fee_type', 'academic_year', 'grade'
    )
    serializer_class = FeeStructureSerializer
    permission_classes = [IsSchoolAdminOrReadOnly]
    tenant_lookup = 'academic_year__organization'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['fee_type__name', 'grade__name', 'academic_year__name']
    ordering_fields = ['amount', 'due_day', 'created_at']
    ordering = ['academic_year', 'grade', 'fee_type']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by academic year
        academic_year = self.request.query_params.get('academic_year')
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        # Filter by grade
        grade = self.request.query_params.get('grade')
        if grade:
            queryset = queryset.filter(grade_id=grade)

        # Filter by fee type
        fee_type = self.request.query_params.get('fee_type')
        if fee_type:
            queryset = queryset.filter(fee_type_id=fee_type)

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def bulk_create(self, request):
        """
        Create fee structures for multiple grades at once.

        Request body:
        {
            "fee_type": "uuid",
            "academic_year": "uuid",
            "grades": ["uuid1", "uuid2", ...],
            "amount": 10000.00,
            "due_day": 10,
            "late_fee_per_day": 50.00,
            "max_late_fee": 500.00
        }
        """
        serializer = BulkFeeStructureSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = require_organization(request)

        data = serializer.validated_data
        fee_type = FeeType.all_objects.filter(
            id=data['fee_type'], organization=organization
        ).first()
        academic_year = AcademicYear.all_objects.filter(
            id=data['academic_year'], organization=organization
        ).first()
        if fee_type is None or academic_year is None:
            return Response(
                {'error': 'Fee type or academic year not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        grade_ids = set(data['grades'])
        grades = Grade.objects.filter(id__in=grade_ids, academic_year__organization=organization)
        if grades.count() != len(grade_ids):
            return Response(
                {'error': 'One or more grades were not found'},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_structures = []
        for grade in grades:
            structure, created = FeeStructure.objects.get_or_create(
                fee_type=fee_type,
                academic_year=academic_year,
                grade=grade,
                defaults={
                    'amount': data['amount'],
                    'due_day': data['due_day'],
                    'late_fee_per_day': data['late_fee_per_day'],
                    'max_late_fee': data.get('max_late_fee'),
                    'frequency': data['frequency'],
                    'late_fee_type': data['late_fee_type'],
                    'grace_days': data['grace_days'],
                    'is_refundable': data['is_refundable'],
                    'description': data.get('description', ''),
                }
            )
            if created:
                created_structures.append(structure)

        output_serializer = FeeStructureSerializer(created_structures, many=True)
        return Response({
            'created_count': len(created_structures),
            'structures': output_serializer.data
        }, status=status.HTTP_201_CREATED)


def _is_uuid(value):
    import uuid
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _due_date(year, month, day):
    """Date in the month, clamping legacy due days (29-31) to the month end."""
    from datetime import date
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


class StudentFeeViewSet(OwnStudentScopeMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing student fees.

    list: Get all student fees
    create: Create a new student fee
    retrieve: Get a specific student fee
    update: Update a student fee
    destroy: Delete a student fee
    generate_fees: Bulk generate fees for students
    collect_payment: Collect payment for a student fee
    """
    queryset = StudentFee.objects.select_related(
        'student', 'fee_structure__fee_type', 'fee_structure__grade', 'academic_year'
    ).prefetch_related('payments')
    serializer_class = StudentFeeSerializer
    permission_classes = [AdminOrOwnReadOnly]
    tenant_lookup = 'student__organization'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']
    ordering_fields = ['due_date', 'amount', 'status', 'created_at']
    ordering = ['-due_date']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by student
        student = self.request.query_params.get('student')
        if student:
            queryset = queryset.filter(student_id=student)

        # Filter by academic year
        academic_year = self.request.query_params.get('academic_year')
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by grade
        grade = self.request.query_params.get('grade')
        if grade:
            queryset = queryset.filter(fee_structure__grade_id=grade)

        # Filter by fee type
        fee_type = self.request.query_params.get('fee_type')
        if fee_type:
            queryset = queryset.filter(fee_structure__fee_type_id=fee_type)

        return queryset

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def generate_fees(self, request):
        """
        Bulk generate student fees based on fee structures.

        Request body:
        {
            "academic_year": "uuid",
            "grade": "uuid" (optional),
            "students": ["uuid1", "uuid2"] (optional),
            "fee_types": ["uuid1", "uuid2"] (optional)
        }
        """
        serializer = GenerateFeesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        organization = require_organization(request)

        data = serializer.validated_data
        academic_year = AcademicYear.all_objects.filter(
            id=data['academic_year'], organization=organization
        ).first()
        if academic_year is None:
            return Response(
                {'error': 'Academic year not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get fee structures
        fee_structures = FeeStructure.objects.filter(
            academic_year=academic_year,
            is_active=True
        )

        if data.get('grade'):
            fee_structures = fee_structures.filter(grade_id=data['grade'])

        if data.get('fee_types'):
            fee_structures = fee_structures.filter(fee_type_id__in=data['fee_types'])

        # Get students
        students = Student.objects.filter(status='active', organization=organization)

        if data.get('students'):
            students = students.filter(id__in=data['students'])
        elif data.get('grade'):
            students = students.filter(current_section__grade_id=data['grade'])

        # Generate fees
        created_fees = []
        for structure in fee_structures:
            for student in students:
                # Skip if student's grade doesn't match structure grade
                if student.current_section and student.current_section.grade != structure.grade:
                    continue

                # Check if fee already exists
                existing_fee = StudentFee.objects.filter(
                    student=student,
                    fee_structure=structure,
                    academic_year=academic_year
                ).first()

                if not existing_fee:
                    # Calculate due date (use current month's due day)
                    today = timezone.now().date()
                    due_date = _due_date(today.year, today.month, structure.due_day)
                    if due_date < today:
                        # If due day already passed this month, set to next month
                        if today.month == 12:
                            due_date = _due_date(today.year + 1, 1, structure.due_day)
                        else:
                            due_date = _due_date(today.year, today.month + 1, structure.due_day)

                    fee = StudentFee.objects.create(
                        student=student,
                        fee_structure=structure,
                        academic_year=academic_year,
                        amount=structure.amount,
                        final_amount=structure.amount,
                        due_date=due_date
                    )
                    # Active scholarship awards become discount lines on the new invoice.
                    from welfare.services import apply_scholarships_to_fee
                    apply_scholarships_to_fee(fee)
                    fee.refresh_from_db()
                    created_fees.append(fee)

        output_serializer = StudentFeeSerializer(created_fees, many=True)
        return Response({
            'created_count': len(created_fees),
            'fees': output_serializer.data
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def collect_payment(self, request, pk=None):
        """
        Collect payment for a student fee.

        Request body:
        {
            "amount": 5000.00,
            "payment_date": "2025-01-15",
            "payment_method": "cash",
            "transaction_id": "TXN123",
            "remarks": "Partial payment"
        }
        """
        student_fee = self.get_object()
        serializer = CollectPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # Create payment (the model locks the fee row and rejects overpayment)
        try:
            payment = FeePayment.objects.create(
                student_fee=student_fee,
                amount=data['amount'],
                payment_date=data['payment_date'],
                payment_method=data['payment_method'],
                transaction_id=data.get('transaction_id', ''),
                remarks=data.get('remarks', ''),
                created_by=getattr(request.user, 'profile', None)
            )
        except DjangoValidationError:
            student_fee.refresh_from_db()
            return Response(
                {'error': f'Payment amount exceeds balance due of ₹{student_fee.amount_due}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        student_fee.refresh_from_db()

        payment_serializer = FeePaymentSerializer(payment)
        return Response({
            'payment': payment_serializer.data,
            'updated_balance': str(student_fee.amount_due)
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def apply_discount(self, request, pk=None):
        """
        Apply a FeeDiscount to this fee: {"discount": "<uuid>"}.

        Enforces validity dates, academic year, applicable fee types, the
        discount's max_amount cap and that non-combinable discounts are never
        stacked. Only allowed before any payment on the fee.
        """
        student_fee = self.get_object()
        discount = scope_by_organization(
            FeeDiscount.objects.all(), request
        ).filter(pk=request.data.get('discount')).first() if _is_uuid(request.data.get('discount')) else None
        if discount is None:
            return Response({'error': 'Discount not found'}, status=status.HTTP_404_NOT_FOUND)
        try:
            with db_transaction.atomic():
                student_fee.apply_discount(discount)
        except DjangoValidationError as exc:
            return Response({'error': ' '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        student_fee.refresh_from_db()
        return Response(StudentFeeSerializer(student_fee).data)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def remove_discount(self, request, pk=None):
        """Remove an applied discount: {"discount": "<uuid>"}. Only before any payment."""
        student_fee = self.get_object()
        if student_fee.paid_amount > 0:
            return Response(
                {'error': 'Discounts cannot be changed once payment has started.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        discount_id = request.data.get('discount')
        if not _is_uuid(discount_id) or not student_fee.applied_discounts.filter(pk=discount_id).exists():
            return Response({'error': 'Discount not applied to this fee'}, status=status.HTTP_404_NOT_FOUND)
        student_fee.applied_discounts.remove(discount_id)
        student_fee.recalculate_discount()
        student_fee.refresh_from_db()
        return Response(StudentFeeSerializer(student_fee).data)


class FeePaymentViewSet(OwnStudentScopeMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing fee payments.

    list: Get all payments
    create: Create a new payment
    retrieve: Get a specific payment
    generate_receipt: Generate receipt for a payment
    """
    queryset = FeePayment.objects.select_related(
        'student_fee__student',
        'student_fee__fee_structure__fee_type',
        'created_by'
    )
    serializer_class = FeePaymentSerializer
    permission_classes = [AdminOrOwnReadOnly]
    tenant_lookup = 'student_fee__student__organization'
    student_lookup = 'student_fee__student'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        'receipt_number',
        'student_fee__student__first_name',
        'student_fee__student__last_name',
        'transaction_id'
    ]
    ordering_fields = ['payment_date', 'amount', 'created_at']
    ordering = ['-payment_date']

    http_method_names = ['get', 'post', 'head', 'options']  # Disable PUT, PATCH, DELETE

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by student
        student = self.request.query_params.get('student')
        if student:
            queryset = queryset.filter(student_fee__student_id=student)

        # Filter by payment method
        payment_method = self.request.query_params.get('payment_method')
        if payment_method:
            queryset = queryset.filter(payment_method=payment_method)

        # Filter by date range
        from_date = self.request.query_params.get('from_date')
        to_date = self.request.query_params.get('to_date')
        if from_date:
            queryset = queryset.filter(payment_date__gte=from_date)
        if to_date:
            queryset = queryset.filter(payment_date__lte=to_date)

        return queryset

    def perform_create(self, serializer):
        require_organization(self.request)
        try:
            serializer.save(created_by=getattr(self.request.user, 'profile', None))
        except DjangoValidationError:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'amount': 'Payment exceeds the balance due.'})

    @action(detail=True, methods=['get'], url_path='receipt_pdf')
    def receipt_pdf(self, request, pk=None):
        """Receipt PDF. Admins/staff of this school and the linked parent only
        (get_object is tenant- and own-child-scoped, so others get 404)."""
        from django.http import HttpResponse
        from .pdf_generator import generate_receipt_pdf
        payment = self.get_object()
        from kaksha import pdf_watermark
        response = HttpResponse(pdf_watermark.apply(generate_receipt_pdf(payment), pdf_watermark.requested(request)),
                                content_type='application/pdf')
        filename = ''.join(c for c in payment.receipt_number if c.isalnum() or c in '-_') or str(payment.pk)
        response['Content-Disposition'] = f'attachment; filename="receipt_{filename}.pdf"'
        return response

    @action(detail=True, methods=['get'])
    def generate_receipt(self, request, pk=None):
        """Generate a receipt PDF/JSON for the payment."""
        payment = self.get_object()
        fee_type = payment.student_fee.fee_structure.fee_type

        receipt_data = {
            'receipt_number': payment.receipt_number,
            'payment_date': payment.payment_date,
            'student_name': payment.student_fee.student.full_name,
            'admission_number': payment.student_fee.student.admission_number,
            'grade': payment.student_fee.fee_structure.grade.name,
            'fee_type': fee_type.name if fee_type else '',
            'amount_paid': str(payment.amount),
            'payment_method': payment.get_payment_method_display(),
            'transaction_id': payment.transaction_id,
            'late_fee_amount': str(payment.student_fee.late_fee_amount),
            'total_payable': str(payment.student_fee.total_payable),
            'balance_due': str(payment.student_fee.amount_due),
            'remarks': payment.remarks,
        }

        return Response(receipt_data)


class FeeDiscountViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing fee discounts.

    list: Get all discounts
    create: Create a new discount
    retrieve: Get a specific discount
    update: Update a discount
    destroy: Delete a discount
    """
    queryset = FeeDiscount.objects.prefetch_related('applicable_fee_types')
    serializer_class = FeeDiscountSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'description', 'criteria']
    ordering_fields = ['name', 'value', 'created_at']
    ordering = ['name']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by criteria
        criteria = self.request.query_params.get('criteria')
        if criteria:
            queryset = queryset.filter(criteria=criteria)

        # Filter by discount type
        discount_type = self.request.query_params.get('discount_type')
        if discount_type:
            queryset = queryset.filter(discount_type=discount_type)

        academic_year = self.request.query_params.get('academic_year')
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        if self.request.query_params.get('valid_only') in ('1', 'true', 'True'):
            today = timezone.now().date()
            queryset = queryset.filter(is_active=True).filter(
                Q(valid_from__isnull=True) | Q(valid_from__lte=today),
                Q(valid_to__isnull=True) | Q(valid_to__gte=today),
            )

        return queryset


# Custom actions for reporting and analytics
class FeeReportsViewSet(viewsets.ViewSet):
    """
    ViewSet for fee reports and analytics.

    fee_summary: Overall fee collection summary
    pending_fees: List of pending fees
    overdue_fees: List of overdue fees
    """
    permission_classes = [IsSchoolAdmin]

    @action(detail=False, methods=['get'])
    def fee_summary(self, request):
        """Get overall fee collection summary with statistics."""
        academic_year_id = request.query_params.get('academic_year')

        fees = scope_by_organization(StudentFee.objects.all(), request, 'student__organization')
        if academic_year_id:
            fees = fees.filter(academic_year_id=academic_year_id)

        # Late fees are time-dependent so they are summed through the single
        # StudentFee.late_fee_as_of helper (frozen once a fee is settled).
        total_late_fees = Decimal('0.00')
        overdue_due = Decimal('0.00')
        for fee in fees.select_related('fee_structure'):
            total_late_fees += fee.late_fee_amount
            if fee.status == 'overdue':
                overdue_due += fee.amount_due

        summary = fees.aggregate(
            total_fees=Sum('final_amount'),
            total_collected=Sum('paid_amount'),
            pending_count=Count('id', filter=Q(status='pending')),
            partial_count=Count('id', filter=Q(status='partial')),
            paid_count=Count('id', filter=Q(status='paid')),
            overdue_count=Count('id', filter=Q(status='overdue')),
        )

        total_fees = (summary['total_fees'] or Decimal('0.00')) + total_late_fees
        total_collected = summary['total_collected'] or Decimal('0.00')
        total_pending = total_fees - total_collected

        collection_rate = (total_collected / total_fees * 100) if total_fees > 0 else Decimal('0.00')

        data = {
            'total_fees': total_fees,
            'total_collected': total_collected,
            'total_pending': total_pending,
            'total_late_fees': total_late_fees,
            'total_overdue': overdue_due,
            'pending_count': summary['pending_count'],
            'partial_count': summary['partial_count'],
            'paid_count': summary['paid_count'],
            'overdue_count': summary['overdue_count'],
            'collection_rate': collection_rate.quantize(Decimal('0.01')),
        }

        serializer = FeeSummarySerializer(data)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def pending_fees(self, request):
        """Get list of all pending fees."""
        fees = scope_by_organization(StudentFee.objects.all(), request, 'student__organization').filter(
            status__in=['pending', 'partial']
        ).select_related(
            'student', 'fee_structure__fee_type', 'fee_structure__grade'
        )

        academic_year = request.query_params.get('academic_year')
        if academic_year:
            fees = fees.filter(academic_year_id=academic_year)

        grade = request.query_params.get('grade')
        if grade:
            fees = fees.filter(fee_structure__grade_id=grade)

        serializer = StudentFeeSerializer(fees, many=True)
        return Response({
            'count': fees.count(),
            'fees': serializer.data
        })

    @action(detail=False, methods=['get'])
    def overdue_fees(self, request):
        """Get list of all overdue fees."""
        fees = scope_by_organization(StudentFee.objects.all(), request, 'student__organization').filter(
            status='overdue'
        ).select_related(
            'student', 'fee_structure__fee_type', 'fee_structure__grade'
        )

        academic_year = request.query_params.get('academic_year')
        if academic_year:
            fees = fees.filter(academic_year_id=academic_year)

        grade = request.query_params.get('grade')
        if grade:
            fees = fees.filter(fee_structure__grade_id=grade)

        serializer = StudentFeeSerializer(fees, many=True)
        return Response({
            'count': fees.count(),
            'fees': serializer.data
        })


# Payment Gateway ViewSet
class PaymentGatewayViewSet(viewsets.ViewSet):
    """
    ViewSet for online payment gateway operations.

    create_payment_order: Create Razorpay order for fee payment
    verify_payment: Verify and capture payment
    get_payment_status: Get payment transaction status
    initiate_refund: Initiate refund for a payment (admin only)

    Admins may act on any fee of their school; parents/students only on
    their own child's / own fees.
    """
    permission_classes = [AdminOrOwner]
    throttle_scope = None  # actions below set their own scope

    @action(detail=False, methods=['post'], throttle_scope='payment')
    def create_payment_order(self, request):
        """
        Create a Razorpay payment order for a student fee.

        Request body:
        {
            "student_fee_id": "uuid",
            "amount": 5000.00  (optional, defaults to remaining balance)
        }
        """
        blocked = _demo_payment_block(request)
        if blocked:
            return blocked
        student_fee_id = request.data.get('student_fee_id')
        amount = request.data.get('amount')

        if not student_fee_id:
            return Response(
                {'error': 'student_fee_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            student_fee = accessible_student_fees(request).select_related(
                'student',
                'fee_structure__fee_type',
                'fee_structure__grade',
                'academic_year',
            ).get(id=student_fee_id)
        except (DjangoValidationError, ValueError, TypeError):
            return Response(
                {'error': 'Invalid student_fee_id'},
                status=status.HTTP_400_BAD_REQUEST
            )
        except StudentFee.DoesNotExist:
            return Response(
                {'error': 'Student fee not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if student_fee.amount_due <= 0:
            return Response(
                {'error': 'Nothing is due on this fee'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate amount
        if amount is None:
            amount = student_fee.amount_due
        else:
            try:
                amount = _parse_amount(amount)
            except ValueError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
            if amount > student_fee.amount_due:
                return Response(
                    {'error': f'Amount exceeds balance due of ₹{student_fee.amount_due}'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        try:
            # Atomic: if anything after the gateway call fails, no
            # half-created PaymentTransaction is left behind.
            with db_transaction.atomic():
                transaction = razorpay_service.create_order(student_fee, amount)

                student = student_fee.student
                student_email = getattr(student, 'email', '')
                student_phone = getattr(student, 'phone', '')

                # If the student has no contact, use a parent's (primary first)
                if not student_email or not student_phone:
                    parent = (
                        student.parents_list.filter(studentparent__is_primary=True).first()
                        or student.parents_list.first()
                    )
                    if parent:
                        student_email = student_email or parent.email
                        student_phone = student_phone or parent.phone

                response_data = {
                    'order_id': transaction.razorpay_order_id,
                    'amount': str(transaction.amount),
                    'currency': transaction.currency,
                    'razorpay_key': settings.RAZORPAY_KEY_ID,
                    'transaction_id': str(transaction.id),
                    'student_name': student.full_name,
                    'student_email': student_email,
                    'student_phone': student_phone,
                    'fee_details': {
                        'fee_type': student_fee.fee_structure.fee_type.name,
                        'grade': student_fee.fee_structure.grade.name,
                        'academic_year': student_fee.academic_year.name,
                        'due_date': student_fee.due_date.isoformat(),
                        'total_amount': str(student_fee.final_amount),
                        'paid_amount': str(student_fee.paid_amount),
                        'balance': str(student_fee.amount_due),
                    }
                }

            return Response(response_data, status=status.HTTP_201_CREATED)

        except ValueError as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.exception("create_payment_order failed")
            return Response(
                {'error': 'Could not create the payment order'},
                status=status.HTTP_502_BAD_GATEWAY
            )

    @action(detail=False, methods=['post'], throttle_scope='payment')
    def verify_payment(self, request):
        """
        Verify Razorpay payment signature and capture payment.

        Request body:
        {
            "razorpay_order_id": "order_xxx",
            "razorpay_payment_id": "pay_xxx",
            "razorpay_signature": "signature_xxx"
        }
        """
        blocked = _demo_payment_block(request)
        if blocked:
            return blocked
        razorpay_order_id = request.data.get('razorpay_order_id')
        razorpay_payment_id = request.data.get('razorpay_payment_id')
        razorpay_signature = request.data.get('razorpay_signature')

        if not all([razorpay_order_id, razorpay_payment_id, razorpay_signature]):
            return Response(
                {'error': 'Missing required payment verification parameters'},
                status=status.HTTP_400_BAD_REQUEST
            )

        transaction = accessible_transactions(request).select_related(
            'student_fee__student', 'fee_payment'
        ).filter(razorpay_order_id=str(razorpay_order_id)).first()
        if transaction is None:
            return Response(
                {'error': 'Transaction not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        try:
            result = razorpay_service.verify_and_capture_payment(
                str(razorpay_order_id),
                str(razorpay_payment_id),
                str(razorpay_signature),
                created_by=getattr(request.user, 'profile', None),
                transaction=transaction,
            )
        except ValueError as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )

        fee_payment = result['fee_payment']
        student_fee = result['transaction'].student_fee
        student_fee.refresh_from_db()
        return Response({
            'success': result['success'],
            'message': result['message'],
            'receipt_number': fee_payment.receipt_number,
            'amount_paid': str(fee_payment.amount),
            'balance_due': str(student_fee.amount_due),
            'payment_id': str(fee_payment.id),
            'transaction_id': str(result['transaction'].id),
        })

    @action(detail=True, methods=['get'])
    def get_payment_status(self, request, pk=None):
        """
        Get payment transaction status.

        URL: /payments/gateway/{transaction_id}/get_payment_status/
        """
        try:
            transaction = accessible_transactions(request).select_related(
                'student_fee__student',
                'student_fee__fee_structure__fee_type',
                'fee_payment'
            ).get(id=pk)
        except (PaymentTransaction.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Transaction not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        fee_type = transaction.student_fee.fee_structure.fee_type
        response_data = {
            'transaction_id': str(transaction.id),
            'razorpay_order_id': transaction.razorpay_order_id,
            'razorpay_payment_id': transaction.razorpay_payment_id,
            'status': transaction.status,
            'amount': str(transaction.amount),
            'currency': transaction.currency,
            'created_at': transaction.created_at.isoformat(),
            'payment_completed_at': transaction.payment_completed_at.isoformat() if transaction.payment_completed_at else None,
            'student_name': transaction.student_fee.student.full_name,
            'fee_type': fee_type.name if fee_type else '',
            'is_successful': transaction.is_successful,
            'is_failed': transaction.is_failed,
        }

        if transaction.fee_payment:
            response_data['receipt_number'] = transaction.fee_payment.receipt_number
            response_data['payment_id'] = str(transaction.fee_payment.id)

        if transaction.is_failed:
            response_data['error_code'] = transaction.error_code
            response_data['error_description'] = transaction.error_description

        return Response(response_data)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def initiate_refund(self, request, pk=None):
        """
        Initiate refund for a payment transaction (admin only).

        URL: /payments/gateway/{transaction_id}/initiate_refund/
        Request body:
        {
            "amount": 5000.00,  (optional, defaults to the remaining amount)
            "reason": "Duplicate payment"
        }
        """
        blocked = _demo_payment_block(request)
        if blocked:
            return blocked
        try:
            transaction = accessible_transactions(request).get(id=pk)
        except (PaymentTransaction.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Transaction not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        amount = request.data.get('amount')
        if amount not in (None, ''):
            try:
                amount = _parse_amount(amount)
            except ValueError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        else:
            amount = None

        reason = request.data.get('reason', '')

        try:
            result = razorpay_service.initiate_refund(
                str(transaction.id),
                amount=amount,
                reason=reason
            )
        except ValueError as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )

        return Response({
            'success': result['success'],
            'message': result['message'],
            'refund_id': result['refund_id'],
            'refund_amount': str(result['refund_amount']),
            'transaction_status': result['transaction'].status,
        })


class FeeReminderViewSet(viewsets.ViewSet):
    """
    Admin-only fee reminder controls for the request's school.

    GET/PATCH settings   read / update the school's reminder settings
    POST send_now        send today's due reminders ({"dry_run": true} previews counts)
    GET  log             paginated reminder log, newest first

    There is no separate accountant role in this system; school_admin (and
    super_admin acting for a school) is the finance role. Parents, students
    and teachers get 403.
    """
    permission_classes = [IsSchoolAdmin]

    @staticmethod
    def _settings_payload(cfg):
        return {
            'enabled': bool(cfg.enabled),
            'days_before_due': list(cfg.days_before_due or []),
            'overdue_every_days': cfg.overdue_every_days,
            'max_overdue_reminders': cfg.max_overdue_reminders,
            'send_sms': cfg.send_sms,
            'send_email': cfg.send_email,
        }

    @action(detail=False, methods=['get', 'patch'], url_path='settings')
    def reminder_settings(self, request):
        organization = require_organization(request)
        if request.method == 'GET':
            return Response(self._settings_payload(reminders.get_settings(organization)))
        serializer = FeeReminderSettingsSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        row, _ = FeeReminderSettings.all_objects.get_or_create(organization=organization)
        for key, value in serializer.validated_data.items():
            setattr(row, key, value)
        row.save()
        return Response(self._settings_payload(row))

    @action(detail=False, methods=['post'], url_path='send_now')
    def send_now(self, request):
        organization = require_organization(request)
        serializer = FeeReminderRunSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        dry_run = serializer.validated_data['dry_run']
        fee_ids = serializer.validated_data.get('student_fees')
        if not dry_run and not reminders.get_settings(organization).enabled:
            return Response(
                {'detail': 'Fee reminders are turned off. Turn them on in the settings first.'},
                status=status.HTTP_400_BAD_REQUEST)
        return Response(reminders.run_reminders(
            organization, dry_run=dry_run, fee_ids=fee_ids))

    @action(detail=False, methods=['get'], url_path='log')
    def log(self, request):
        from rest_framework.pagination import PageNumberPagination
        organization = require_organization(request)
        qs = (FeeReminderLog.all_objects.filter(organization=organization)
              .select_related('student_fee__student', 'student_fee__fee_structure__fee_type')
              .order_by('-sent_at', '-id'))
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(FeeReminderLogSerializer(page, many=True).data)
