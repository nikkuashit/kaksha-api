"""
Fee heads (exam, transport, uniform, tuition, admission, custom) and the
school-level receipt template. Imported from fees/models.py so Django sees
them as part of the fees app.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from tenants.models import TenantScopedModel


class FeeHead(TenantScopedModel):
    """A reporting/tax bucket a fee structure belongs to (e.g. Tuition, Transport)."""
    KIND_CHOICES = [
        ('tuition', 'Tuition'),
        ('admission', 'Admission'),
        ('exam', 'Exam'),
        ('transport', 'Transport'),
        ('uniform', 'Uniform'),
        ('custom', 'Custom'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='custom')
    description = models.TextField(blank=True)
    gst_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="GST/tax percent included in the amount (0 = not taxable; most education fees are exempt)",
    )
    is_refundable = models.BooleanField(default=False)
    receipt_series = models.CharField(
        max_length=10, blank=True, default='',
        help_text="Optional receipt number prefix for payments on this head (overrides the school prefix)",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fee Head"
        verbose_name_plural = "Fee Heads"
        ordering = ['name']
        unique_together = [['organization', 'code']]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def split_tax(self, gross):
        """(net, tax) of a tax-inclusive ``gross`` amount."""
        gross = Decimal(gross)
        if not self.gst_percent:
            return gross, Decimal('0.00')
        tax = (gross * self.gst_percent / (Decimal(100) + self.gst_percent)).quantize(Decimal('0.01'))
        return gross - tax, tax


class ReceiptTemplate(TenantScopedModel):
    """School-level look of the fee receipt PDF (one row per school)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    header_text = models.TextField(blank=True, help_text="Lines under the school name (address, affiliation no., phone)")
    logo = models.ImageField(upload_to='receipt_logos/', null=True, blank=True)
    footer_text = models.TextField(blank=True)
    terms = models.TextField(blank=True, help_text="Terms and conditions printed at the bottom")
    show_head_breakdown = models.BooleanField(default=True)
    numbering_prefix = models.CharField(max_length=10, default='RCP')
    signatory_name = models.CharField(max_length=100, blank=True)
    signatory_title = models.CharField(max_length=100, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Receipt Template"
        verbose_name_plural = "Receipt Templates"
        constraints = [
            models.UniqueConstraint(fields=['organization'], name='uniq_receipt_template_per_org'),
        ]

    def __str__(self):
        return f"Receipt template for {self.organization_id}"
