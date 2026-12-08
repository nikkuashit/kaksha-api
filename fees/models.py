"""
Fee Management App - Fee Structure, Discounts, and Payments

This module handles:
- Fee types and structures per academic year and grade
- Discount rules and eligibility
- Student fee assignments
- Payment tracking and receipts
"""

import uuid
from datetime import date
from decimal import Decimal
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone

from tenants.models import TenantScopedModel


class FeeType(TenantScopedModel):
    """
    Types of fees available in the school.
    Examples: Tuition, Transport, Library, Laboratory, Sports, etc.
    """
    FREQUENCY_CHOICES = [
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
        ('one_time', 'One Time'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=100)
    code = models.CharField(
        max_length=20,
        help_text="Short code for the fee type (e.g., TUI, TRA, LIB)"
    )
    description = models.TextField(blank=True)

    # Fee characteristics
    is_recurring = models.BooleanField(
        default=True,
        help_text="Whether this fee recurs (e.g., monthly tuition vs one-time admission)"
    )
    frequency = models.CharField(
        max_length=20,
        choices=FREQUENCY_CHOICES,
        default='yearly',
        help_text="Default frequency for this fee type"
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Type"
        verbose_name_plural = "Fee Types"
        ordering = ['name']
        unique_together = [['organization', 'code']]

    def __str__(self):
        return f"{self.name} ({self.code})"


class FeeStructure(models.Model):
    """
    Fee structure defining amount for a specific academic year and grade.
    This is the master fee definition that gets applied to students.
    """
    FREQUENCY_CHOICES = [
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('half_yearly', 'Half Yearly'),
        ('yearly', 'Yearly'),
        ('one_time', 'One Time'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Core relationships
    fee_type = models.ForeignKey(
        FeeType,
        on_delete=models.CASCADE,
        related_name='fee_structures',
        null=True,  # Temporarily nullable for migration
        blank=True
    )
    fee_head = models.ForeignKey(
        'fees.FeeHead',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fee_structures',
        help_text="Reporting/tax head; derived from the fee type when left empty"
    )
    academic_year = models.ForeignKey(
        'academics.AcademicYear',
        on_delete=models.CASCADE,
        related_name='fee_structures'
    )
    grade = models.ForeignKey(
        'academics.Grade',
        on_delete=models.CASCADE,
        related_name='fee_structures'
    )

    # Fee details
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))]
    )

    # Due date settings
    due_day = models.IntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
        help_text="Day of month when fee is due (1-28)"
    )

    description = models.TextField(blank=True, default='')
    frequency = models.CharField(
        max_length=20,
        choices=FREQUENCY_CHOICES,
        default='yearly',
        help_text="How often this fee is billed"
    )
    is_refundable = models.BooleanField(default=False)

    # Late fee settings
    LATE_FEE_TYPE_CHOICES = [
        ('none', 'None'),
        ('daily_fixed', 'Fixed amount per day'),
        ('one_time_fixed', 'One-time fixed amount'),
        ('percentage_per_month', 'Percentage of fee per month'),
    ]
    late_fee_type = models.CharField(
        max_length=24,
        choices=LATE_FEE_TYPE_CHOICES,
        default='daily_fixed',
        help_text="How the late fee accrues. late_fee_per_day holds the value "
                  "(amount per day / one-time amount / percent per month)."
    )
    grace_days = models.PositiveIntegerField(
        default=0,
        help_text="Days after the due date before any late fee accrues"
    )
    late_fee_per_day = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Late fee value: amount per day (daily_fixed), flat amount "
                  "(one_time_fixed) or percent per month (percentage_per_month)"
    )
    max_late_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Maximum late fee that can be charged"
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Structure"
        verbose_name_plural = "Fee Structures"
        ordering = ['academic_year', 'grade', 'fee_type']
        unique_together = ['academic_year', 'grade', 'fee_type']

    def __str__(self):
        return f"{self.fee_type.name} - {self.grade.name} ({self.academic_year.name})"

    def save(self, *args, **kwargs):
        if not self.fee_head_id and self.fee_type_id:
            from .heads import head_for_fee_type
            self.fee_head = head_for_fee_type(self.fee_type)
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                kwargs['update_fields'] = list(update_fields) + ['fee_head']
        super().save(*args, **kwargs)

    def calculate_late_fee(self, days_overdue, base_amount=None):
        """
        Late fee for ``days_overdue`` EFFECTIVE days (i.e. days past the due
        date AFTER the grace days were subtracted). This is the single
        computation behind StudentFee.late_fee_amount.

        - none: 0
        - daily_fixed: value * days
        - one_time_fixed: value once any effective day exists
        - percentage_per_month: value% of ``base_amount`` for every started
          30-day block (1-30 days = 1 month, 31-60 = 2, ...)
        The result is capped at max_late_fee when set.
        """
        if days_overdue <= 0 or self.late_fee_type == 'none':
            return Decimal('0.00')

        value = self.late_fee_per_day
        if self.late_fee_type == 'one_time_fixed':
            late_fee = value
        elif self.late_fee_type == 'percentage_per_month':
            months = -(-int(days_overdue) // 30)
            late_fee = (Decimal(base_amount or 0) * value / Decimal(100)) * months
        else:  # daily_fixed
            late_fee = value * Decimal(days_overdue)

        if self.max_late_fee is not None:
            late_fee = min(late_fee, self.max_late_fee)

        return late_fee.quantize(Decimal('0.01'))


class FeeDiscount(TenantScopedModel):
    """
    Discount rules that can be applied to student fees.
    Supports various criteria like sibling discount, merit scholarship, etc.
    """
    DISCOUNT_TYPE_CHOICES = [
        ('percentage', 'Percentage'),
        ('fixed', 'Fixed Amount'),
    ]

    CRITERIA_CHOICES = [
        ('sibling', 'Sibling Discount'),
        ('merit', 'Merit Scholarship'),
        ('staff_ward', 'Staff Ward'),
        ('scholarship', 'General Scholarship'),
        ('financial_aid', 'Financial Aid'),
        ('sports_quota', 'Sports Quota'),
        ('early_bird', 'Early Bird Payment'),
        ('custom', 'Custom/Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    # Discount calculation
    discount_type = models.CharField(
        max_length=20,
        choices=DISCOUNT_TYPE_CHOICES,
        default='percentage'
    )
    value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Percentage or fixed amount"
    )

    # Eligibility criteria
    criteria = models.CharField(
        max_length=20,
        choices=CRITERIA_CHOICES,
        default='custom'
    )

    # Applicable fee types (M2M relationship)
    applicable_fee_types = models.ManyToManyField(
        FeeType,
        blank=True,
        related_name='discounts',
        help_text="Leave empty to apply to all fee types"
    )

    code = models.CharField(max_length=30, blank=True, default='')
    academic_year = models.ForeignKey(
        'academics.AcademicYear',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fee_discounts',
        help_text="Restrict to one academic year (empty = any)"
    )
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    is_combinable = models.BooleanField(
        default=True,
        help_text="If false, this discount cannot be stacked with any other on one fee"
    )
    max_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Cap on the discount amount given on a single fee"
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Discount"
        verbose_name_plural = "Fee Discounts"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.get_criteria_display()})"

    def is_valid_on(self, on_date=None):
        """Active and inside its validity window on ``on_date`` (default today)."""
        on_date = on_date or timezone.now().date()
        if not self.is_active:
            return False
        if self.valid_from and on_date < self.valid_from:
            return False
        if self.valid_to and on_date > self.valid_to:
            return False
        return True

    def calculate_discount(self, base_amount):
        """Discount amount for ``base_amount``: type/value, then max_amount cap."""
        if self.discount_type == 'percentage':
            discount = (base_amount * self.value / 100).quantize(Decimal('0.01'))
        else:
            discount = min(self.value, base_amount)

        if self.max_amount is not None:
            discount = min(discount, self.max_amount)

        return discount


class StudentFee(models.Model):
    """
    Assigned fee for a specific student.
    Links a student to a fee structure with optional discounts.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('partial', 'Partially Paid'),
        ('paid', 'Paid'),
        ('overdue', 'Overdue'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Core relationships
    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='student_fees'
    )
    fee_structure = models.ForeignKey(
        FeeStructure,
        on_delete=models.CASCADE,
        related_name='student_fees'
    )
    academic_year = models.ForeignKey(
        'academics.AcademicYear',
        on_delete=models.CASCADE,
        related_name='student_fees'
    )

    # Amounts
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Original fee amount from structure"
    )
    discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Total discount applied"
    )
    final_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Amount after discount (amount - discount)"
    )

    # Payment tracking
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )
    due_date = models.DateField()
    paid_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Total amount paid so far"
    )
    balance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Remaining balance (final_amount - paid_amount)"
    )

    late_fee_charged = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Late fee frozen at the moment the fee was fully settled"
    )
    applied_discounts = models.ManyToManyField(
        FeeDiscount,
        blank=True,
        related_name='student_fees'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Student Fee"
        verbose_name_plural = "Student Fees"
        ordering = ['-due_date', 'student']
        indexes = [
            models.Index(fields=['student', 'academic_year']),
            models.Index(fields=['status']),
            models.Index(fields=['due_date']),
        ]

    def __str__(self):
        return f"{self.student.full_name} - {self.fee_structure.fee_type.name} ({self.status})"

    @property
    def is_overdue(self):
        """Check if fee is past due date."""
        return self.status not in ['paid'] and timezone.now().date() > self.due_date

    def late_fee_as_of(self, as_of=None):
        """
        THE late-fee helper; every number in the API comes from here.

        Settled fees (status 'paid') report the frozen ``late_fee_charged``;
        waived/cancelled fees owe none; otherwise the fee accrues live from
        the structure: (days past due - grace_days) fed to
        FeeStructure.calculate_late_fee.
        """
        if self.status == 'paid':
            return self.late_fee_charged
        if self.status in ('waived', 'cancelled'):
            return Decimal('0.00')
        as_of = as_of or timezone.now().date()
        due = self.due_date
        if isinstance(due, str):
            due = date.fromisoformat(due)
        effective = (as_of - due).days - self.fee_structure.grace_days
        return self.fee_structure.calculate_late_fee(effective, self.final_amount)

    @property
    def late_fee_amount(self):
        return self.late_fee_as_of()

    @property
    def days_overdue(self):
        if self.status == 'paid':
            return 0
        due = self.due_date
        if isinstance(due, str):
            due = date.fromisoformat(due)
        return max(0, (timezone.now().date() - due).days)

    @property
    def total_payable(self):
        """final_amount plus the late fee: what must be paid to settle the fee."""
        return self.final_amount + self.late_fee_amount

    @property
    def amount_due(self):
        """Outstanding amount including late fee (never negative)."""
        return max(Decimal('0.00'), self.total_payable - self.paid_amount)

    def update_status(self):
        """Update status based on payments and due date."""
        late_fee = self.late_fee_as_of()
        if self.paid_amount >= self.final_amount + late_fee:
            if self.status != 'paid':
                self.late_fee_charged = late_fee
            self.status = 'paid'
            self.balance = Decimal('0.00')
        elif self.paid_amount > 0:
            self.status = 'partial'
            self.balance = self.final_amount + late_fee - self.paid_amount
        elif self.is_overdue:
            self.status = 'overdue'
            self.balance = self.final_amount - self.paid_amount
        else:
            self.status = 'pending'
            self.balance = self.final_amount - self.paid_amount

        self.save(update_fields=['paid_amount', 'status', 'balance', 'late_fee_charged', 'updated_at'])

    def save(self, *args, **kwargs):
        """Calculate final amount and balance before saving."""
        if not self.final_amount or self.final_amount == 0:
            self.final_amount = self.amount - self.discount

        self.balance = self.final_amount - self.paid_amount

        super().save(*args, **kwargs)

    def apply_discount(self, discount, on_date=None):
        """
        Apply a FeeDiscount to this fee (only before any payment).

        Enforces validity window/academic year/fee-type applicability and that
        a non-combinable discount is never stacked with another. The total
        discount is recomputed from the original ``amount`` and never
        exceeds it. Raises django ValidationError.
        """
        from django.core.exceptions import ValidationError
        on_date = on_date or timezone.now().date()
        if self.paid_amount > 0:
            raise ValidationError('Discounts cannot be changed once payment has started.')
        if not discount.is_active:
            raise ValidationError('This discount is not active.')
        if discount.valid_from and on_date < discount.valid_from:
            raise ValidationError('This discount is not valid yet.')
        if discount.valid_to and on_date > discount.valid_to:
            raise ValidationError('This discount has expired.')
        if discount.academic_year_id and discount.academic_year_id != self.academic_year_id:
            raise ValidationError('This discount is for a different academic year.')
        fee_type_ids = set(discount.applicable_fee_types.values_list('id', flat=True))
        if fee_type_ids and self.fee_structure.fee_type_id not in fee_type_ids:
            raise ValidationError('This discount does not apply to this fee type.')
        existing = list(self.applied_discounts.all())
        if any(d.pk == discount.pk for d in existing):
            raise ValidationError('This discount is already applied.')
        if existing and (not discount.is_combinable or any(not d.is_combinable for d in existing)):
            raise ValidationError('A non-combinable discount cannot be combined with another discount.')
        self.applied_discounts.add(discount)
        self.recalculate_discount()

    def recalculate_discount(self):
        total = sum(
            (d.calculate_discount(self.amount) for d in self.applied_discounts.all()),
            Decimal('0.00'),
        )
        # Scholarship lines (welfare app) are discount lines on top of the rules.
        lines = getattr(self, 'scholarship_lines', None)
        if lines is not None:
            total += sum((l.amount for l in lines.all()), Decimal('0.00'))
        self.discount = min(total, self.amount)
        self.final_amount = self.amount - self.discount
        self.balance = self.final_amount - self.paid_amount
        self.save(update_fields=['discount', 'final_amount', 'balance', 'updated_at'])


class FeePayment(models.Model):
    """
    Individual payment record against a student fee.
    Supports partial payments and multiple payment methods.
    """
    PAYMENT_METHOD_CHOICES = [
        ('cash', 'Cash'),
        ('cheque', 'Cheque'),
        ('online', 'Online Payment'),
        ('bank_transfer', 'Bank Transfer'),
        ('upi', 'UPI'),
        ('card', 'Credit/Debit Card'),
        ('dd', 'Demand Draft'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Core relationships
    student_fee = models.ForeignKey(
        StudentFee,
        on_delete=models.CASCADE,
        related_name='payments'
    )

    # Payment details
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))]
    )
    payment_date = models.DateField()
    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
        default='cash'
    )

    # Receipt information
    receipt_number = models.CharField(
        max_length=50,
        unique=True,
        help_text="Auto-generated receipt number"
    )

    # Transaction details (for non-cash payments)
    transaction_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="External transaction reference"
    )

    # Additional info
    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        'accounts.UserProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fee_payments_created'
    )

    class Meta:
        verbose_name = "Fee Payment"
        verbose_name_plural = "Fee Payments"
        ordering = ['-payment_date', '-created_at']
        indexes = [
            models.Index(fields=['student_fee']),
            models.Index(fields=['payment_date']),
            models.Index(fields=['receipt_number']),
        ]

    def __str__(self):
        return f"Receipt #{self.receipt_number} - ₹{self.amount}"

    def save(self, *args, **kwargs):
        """Generate receipt number if not provided and update student fee."""
        if not self.receipt_number:
            self.receipt_number = self.generate_receipt_number(self._receipt_prefix())

        from django.core.exceptions import ValidationError
        from django.db import transaction as db_transaction

        is_new = self._state.adding
        with db_transaction.atomic():
            if is_new:
                # Lock the fee row so concurrent payments can't overpay it.
                fee = StudentFee.objects.select_for_update().get(pk=self.student_fee_id)
                # Late fee is payable: the ceiling is final_amount + late fee.
                if fee.paid_amount + self.amount > fee.total_payable:
                    raise ValidationError('Payment exceeds the balance due.')
                self.student_fee = fee
            super().save(*args, **kwargs)

            # Update student fee paid amount and status
            if is_new:
                self.student_fee.paid_amount += self.amount
                self.student_fee.update_status()

    def _receipt_prefix(self):
        """Series for this payment: head series > school ReceiptTemplate prefix > RCP."""
        from .heads import receipt_prefix
        try:
            fee = self.student_fee
            return receipt_prefix(fee.student.organization, fee.fee_structure.fee_head)
        except Exception:
            return 'RCP'

    @staticmethod
    def generate_receipt_number(series='RCP'):
        """Generate a unique receipt number."""
        from django.db.models import Max

        # Format: <series>-YYYYMMDD-XXXX (series defaults to RCP)
        today = timezone.now().date()
        prefix = f"{series or 'RCP'}-{today.strftime('%Y%m%d')}"

        # Get the last receipt number for today
        # (compare numerically: lexicographic Max breaks above 9999)
        last_num = 0
        for number in FeePayment.objects.filter(
            receipt_number__startswith=prefix
        ).values_list('receipt_number', flat=True):
            try:
                last_num = max(last_num, int(number.split('-')[-1]))
            except (ValueError, IndexError):
                continue
        new_num = last_num + 1

        return f"{prefix}-{new_num:04d}"


class PaymentTransaction(models.Model):
    """
    Payment gateway transaction tracking for online payments.
    Stores Razorpay payment details and status.
    """
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('pending', 'Pending'),
        ('authorized', 'Authorized'),
        ('captured', 'Captured'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
        ('partially_refunded', 'Partially Refunded'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Core relationships
    student_fee = models.ForeignKey(
        StudentFee,
        on_delete=models.CASCADE,
        related_name='payment_transactions'
    )
    fee_payment = models.OneToOneField(
        FeePayment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='transaction',
        help_text="Linked after successful payment verification"
    )

    # Razorpay transaction details
    razorpay_order_id = models.CharField(
        max_length=100,
        unique=True,
        help_text="Razorpay order ID"
    )
    razorpay_payment_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Razorpay payment ID (after successful payment)"
    )
    razorpay_signature = models.CharField(
        max_length=255,
        blank=True,
        help_text="Razorpay signature for verification"
    )

    # Payment details
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
        help_text="Amount in rupees"
    )
    currency = models.CharField(
        max_length=3,
        default='INR'
    )

    # Status tracking
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='created'
    )

    # Additional metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional payment metadata (student info, fee details, etc.)"
    )

    # Refund tracking
    refund_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Amount refunded"
    )
    refund_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Razorpay refund ID"
    )
    refund_reason = models.TextField(blank=True)

    # Error tracking
    error_code = models.CharField(max_length=50, blank=True)
    error_description = models.TextField(blank=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    payment_completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Payment Transaction"
        verbose_name_plural = "Payment Transactions"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['razorpay_order_id']),
            models.Index(fields=['razorpay_payment_id']),
            models.Index(fields=['status']),
            models.Index(fields=['student_fee']),
        ]

    def __str__(self):
        return f"Transaction {self.razorpay_order_id} - {self.status}"

    @property
    def is_successful(self):
        """Check if transaction was successful."""
        return self.status in ['captured', 'authorized']

    @property
    def is_failed(self):
        """Check if transaction failed."""
        return self.status == 'failed'

    @property
    def can_refund(self):
        """Check if transaction can be refunded."""
        return (
            self.status in ['captured', 'authorized', 'partially_refunded'] and
            self.refund_amount < self.amount
        )


# ==============================================================================
# FEE REMINDERS
# ==============================================================================

def default_days_before_due():
    return [3, 0]


class FeeReminderSettings(TenantScopedModel):
    """
    Per-school fee reminder configuration (at most one row per school).
    No row means "reminders off": parents are never messaged until an admin
    turns them on. See fees/reminders.py for the stage rules.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enabled = models.BooleanField(default=False)
    days_before_due = models.JSONField(
        default=default_days_before_due,
        help_text="Days before the due date to remind; 0 means on the due date, e.g. [3, 0]",
    )
    overdue_every_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(90)])
    max_overdue_reminders = models.PositiveSmallIntegerField(
        default=4, validators=[MaxValueValidator(20)])
    # In-app + push always go out. SMS/email are only RECORDED (no provider yet).
    send_sms = models.BooleanField(default=False)
    send_email = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Reminder Settings"
        verbose_name_plural = "Fee Reminder Settings"
        constraints = [
            models.UniqueConstraint(fields=['organization'], name='uniq_fee_reminder_settings_per_org'),
        ]

    def __str__(self):
        return f"Fee reminders for {self.organization_id} ({'on' if self.enabled else 'off'})"


class FeeReminderLog(TenantScopedModel):
    """One row per (fee, stage, channel); the unique constraint makes sending idempotent."""
    CHANNEL_CHOICES = [
        ('in_app', 'In-app + push'),
        ('sms', 'SMS (recorded only)'),
        ('email', 'Email (recorded only)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student_fee = models.ForeignKey(
        StudentFee, on_delete=models.CASCADE, related_name='reminder_logs')
    stage = models.CharField(max_length=20, help_text="before_3, due_today, overdue_7, ...")
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    sent_at = models.DateTimeField(default=timezone.now)
    success = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    recipients = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Fee Reminder Log"
        verbose_name_plural = "Fee Reminder Logs"
        ordering = ['-sent_at']
        constraints = [
            models.UniqueConstraint(
                fields=['student_fee', 'stage', 'channel'], name='uniq_fee_reminder_fee_stage_channel'),
        ]
        indexes = [models.Index(fields=['organization', '-sent_at'])]

    def __str__(self):
        return f"{self.stage}/{self.channel} for {self.student_fee_id}"


from .models_heads import FeeHead, ReceiptTemplate  # noqa: E402,F401
