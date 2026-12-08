"""
Admission category tags (RTE / quota) and scholarships.

Side tables, deliberately: nothing here adds columns to academics.Student.
A scholarship award reduces fee invoices through FeeScholarshipLine rows
(discount lines on a StudentFee); see welfare/services.py.
"""
import uuid
from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models

from tenants.models import TenantScopedModel


class StudentCategory(TenantScopedModel):
    CATEGORY_CHOICES = [
        ('general', 'General'),
        ('rte', 'RTE 25% quota'),
        ('staff_ward', 'Staff ward'),
        ('sibling', 'Sibling'),
        ('sports_quota', 'Sports quota'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.OneToOneField(
        'academics.Student', on_delete=models.CASCADE, related_name='admission_category_tag')
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='general')
    is_rte = models.BooleanField(default=False, help_text="Admitted under the RTE 25% quota")
    rte_reference_no = models.CharField(max_length=60, blank=True, help_text="RTE allotment / reference number")
    remarks = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Student admission category"
        ordering = ['-created_at', 'id']
        verbose_name_plural = "Student admission categories"
        indexes = [models.Index(fields=['organization', 'category'])]

    def save(self, *args, **kwargs):
        if self.category == 'rte':
            self.is_rte = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student_id}: {self.category}{' (RTE)' if self.is_rte else ''}"


class Scholarship(TenantScopedModel):
    TYPE_CHOICES = [('percentage', 'Percentage'), ('fixed', 'Fixed amount')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    sponsor = models.CharField(max_length=120, blank=True)
    scholarship_type = models.CharField(max_length=12, choices=TYPE_CHOICES, default='percentage')
    value = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
        help_text="Percent of each applicable invoice, or a fixed total amount (default for awards)")
    applicable_fee_heads = models.ManyToManyField(
        'fees.FeeHead', blank=True, related_name='scholarships',
        help_text="Leave empty to apply to every fee head")
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class StudentScholarship(TenantScopedModel):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('active', 'Active'),
        ('suspended', 'Suspended'),
        ('revoked', 'Revoked'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey('academics.Student', on_delete=models.CASCADE, related_name='scholarships')
    scholarship = models.ForeignKey(Scholarship, on_delete=models.CASCADE, related_name='awards')
    value = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.01'))],
        help_text="Override of the scholarship value for this student (percent or fixed total)")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='active')
    remarks = models.TextField(blank=True)
    awarded_on = models.DateField(auto_now_add=True)
    awarded_by = models.ForeignKey(
        'accounts.UserProfile', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'scholarship'], condition=~models.Q(status='revoked'),
                name='uniq_open_award_per_student_scholarship'),
        ]

    @property
    def effective_value(self):
        return self.value if self.value is not None else self.scholarship.value

    def __str__(self):
        return f"{self.scholarship_id} -> {self.student_id} ({self.status})"


class FeeScholarshipLine(models.Model):
    """A scholarship discount line on one invoice (StudentFee)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student_fee = models.ForeignKey(
        'fees.StudentFee', on_delete=models.CASCADE, related_name='scholarship_lines')
    award = models.ForeignKey(StudentScholarship, on_delete=models.CASCADE, related_name='lines')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['student_fee', 'award'], name='uniq_scholarship_line'),
        ]

    def __str__(self):
        return f"{self.award_id}: {self.amount} on {self.student_fee_id}"
