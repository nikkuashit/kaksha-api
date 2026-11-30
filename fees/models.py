"""
Fee Management App - Fee Structure, Discounts, and Payments

This module handles:
- Fee types and structures per academic year and grade
- Discount rules and eligibility
- Student fee assignments
- Payment tracking and receipts
"""

import uuid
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
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Core relationships
    fee_type = models.ForeignKey(
        FeeType,
        on_delete=models.CASCADE,
        related_name='fee_structures',
        null=True,  # Temporarily nullable for migration
        blank=True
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

    # Late fee settings
    late_fee_per_day = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="Late fee charged per day after grace period"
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

    def calculate_late_fee(self, days_overdue):
        """Calculate late fee based on days overdue."""
        if days_overdue <= 0:
            return Decimal('0.00')

        late_fee = self.late_fee_per_day * Decimal(days_overdue)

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

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Discount"
        verbose_name_plural = "Fee Discounts"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.get_criteria_display()})"

    def calculate_discount(self, base_amount):
        """Calculate discount amount based on type and value."""
        if self.discount_type == 'percentage':
            discount = (base_amount * self.value / 100).quantize(Decimal('0.01'))
        else:
            discount = min(self.value, base_amount)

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

    def update_status(self):
        """Update status based on payments and due date."""
        if self.paid_amount >= self.final_amount:
            self.status = 'paid'
            self.balance = Decimal('0.00')
        elif self.paid_amount > 0:
            self.status = 'partial'
            self.balance = self.final_amount - self.paid_amount
        elif self.is_overdue:
            self.status = 'overdue'
            self.balance = self.final_amount - self.paid_amount
        else:
            self.status = 'pending'
            self.balance = self.final_amount - self.paid_amount

        self.save(update_fields=['paid_amount', 'status', 'balance', 'updated_at'])

    def save(self, *args, **kwargs):
        """Calculate final amount and balance before saving."""
        if not self.final_amount or self.final_amount == 0:
            self.final_amount = self.amount - self.discount

        self.balance = self.final_amount - self.paid_amount

        super().save(*args, **kwargs)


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
            self.receipt_number = self.generate_receipt_number()

        from django.core.exceptions import ValidationError
        from django.db import transaction as db_transaction

        is_new = self._state.adding
        with db_transaction.atomic():
            if is_new:
                # Lock the fee row so concurrent payments can't overpay it.
                fee = StudentFee.objects.select_for_update().get(pk=self.student_fee_id)
                if fee.paid_amount + self.amount > fee.final_amount:
                    raise ValidationError('Payment exceeds the balance due.')
                self.student_fee = fee
            super().save(*args, **kwargs)

            # Update student fee paid amount and status
            if is_new:
                self.student_fee.paid_amount += self.amount
                self.student_fee.update_status()

    @staticmethod
    def generate_receipt_number():
        """Generate a unique receipt number."""
        from django.db.models import Max

        # Format: RCP-YYYYMMDD-XXXX
        today = timezone.now().date()
        prefix = f"RCP-{today.strftime('%Y%m%d')}"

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
