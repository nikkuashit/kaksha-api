"""
Student Certificates App - Digital Certificate Management

This module handles:
- Certificate templates (Bonafide, Transfer, Character, etc.)
- Certificate generation with QR codes
- QR-based verification for authenticity
- Certificate request and approval workflow

Requirements (FR41-FR48):
- FR41: Generate bonafide certificates
- FR42: Generate transfer certificates
- FR43: Generate character certificates
- FR44: Each certificate has unique ID and QR code
- FR45: QR code links to verification page
- FR46: Verification shows certificate details and authenticity
- FR47: Admin can configure certificate templates
- FR48: Track all certificate requests and issuances
"""

import uuid
import hashlib
import qrcode
import io
import base64
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from django.conf import settings

from tenants.models import TenantScopedModel


# ==============================================================================
# CERTIFICATE TEMPLATES
# ==============================================================================

class CertificateTemplate(TenantScopedModel):
    """
    FR47: Certificate template configuration

    Templates define the layout and content structure for different certificate types.
    """
    CERTIFICATE_TYPES = [
        ('bonafide', 'Bonafide Certificate'),
        ('transfer', 'Transfer Certificate'),
        ('character', 'Character Certificate'),
        ('leaving', 'Leaving Certificate'),
        ('study', 'Study Certificate'),
        ('fee_receipt', 'Fee Receipt'),
        ('admission', 'Admission Letter'),
        ('custom', 'Custom Certificate'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=200)
    certificate_type = models.CharField(
        max_length=50,
        choices=CERTIFICATE_TYPES,
    )

    # Template content (supports placeholders)
    header_text = models.TextField(
        blank=True,
        help_text="Header section text with placeholders like {{school_name}}"
    )
    body_template = models.TextField(
        help_text="Main content template with placeholders like {{student_name}}, {{class}}"
    )
    footer_text = models.TextField(
        blank=True,
        help_text="Footer section text"
    )

    # Styling options (stored as JSON)
    style_config = models.JSONField(
        default=dict,
        help_text="CSS/styling configuration for PDF generation"
    )

    # School branding
    include_school_logo = models.BooleanField(default=True)
    include_school_seal = models.BooleanField(default=True)
    include_qr_code = models.BooleanField(default=True)

    # Signature configuration
    signature_lines = models.JSONField(
        default=list,
        help_text="List of signature lines: [{'title': 'Principal', 'name': 'Dr. XYZ'}]"
    )

    # Numbering format
    number_prefix = models.CharField(
        max_length=20,
        blank=True,
        help_text="Prefix for certificate numbers (e.g., 'BON-', 'TC-')"
    )
    number_format = models.CharField(
        max_length=50,
        default="{prefix}{year}/{seq:05d}",
        help_text="Format: {prefix}, {year}, {seq}"
    )

    # Validity
    validity_days = models.IntegerField(
        null=True,
        blank=True,
        help_text="Certificate validity in days (null = no expiry)"
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_cert_templates'
    )

    class Meta:
        ordering = ['certificate_type']
        unique_together = [['organization', 'certificate_type']]
        indexes = [
            models.Index(fields=['certificate_type', 'is_active']),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_certificate_type_display()})"


# ==============================================================================
# CERTIFICATE REQUESTS
# ==============================================================================

class CertificateRequest(models.Model):
    """
    FR48: Track certificate requests

    Tracks the workflow from request to issuance.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('processing', 'Processing'),
        ('issued', 'Issued'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Request details
    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='certificate_requests'
    )
    template = models.ForeignKey(
        CertificateTemplate,
        on_delete=models.PROTECT,
        related_name='requests'
    )

    # Request metadata
    purpose = models.TextField(
        help_text="Purpose for requesting the certificate"
    )
    additional_info = models.JSONField(
        default=dict,
        help_text="Additional information for certificate (JSON)"
    )

    # Workflow
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )
    requested_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='certificate_requests_made'
    )
    requested_at = models.DateTimeField(auto_now_add=True)

    # Approval
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='certificate_requests_approved'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)

    # Issued certificate link
    certificate = models.OneToOneField(
        'Certificate',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='request'
    )

    # Timestamps
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['student', 'status']),
            models.Index(fields=['status', '-requested_at']),
        ]

    def __str__(self):
        return f"{self.template.certificate_type} request for {self.student}"

    def approve(self, user):
        """Approve the request"""
        self.status = 'approved'
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])

    def reject(self, user, reason=""):
        """Reject the request"""
        self.status = 'rejected'
        self.approved_by = user
        self.approved_at = timezone.now()
        self.rejection_reason = reason
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'rejection_reason', 'updated_at'])


# ==============================================================================
# CERTIFICATES
# ==============================================================================

class Certificate(models.Model):
    """
    FR44-FR46: Digital certificate with QR verification

    Each certificate has:
    - Unique certificate number
    - QR code for verification
    - Verification hash for authenticity
    - PDF file storage
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Certificate identification
    certificate_number = models.CharField(
        max_length=50,
        db_index=True,
        help_text="Unique per template (and therefore per school)"
    )
    verification_code = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        help_text="SHA-256 hash for QR verification"
    )

    # Certificate details
    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='certificates'
    )
    template = models.ForeignKey(
        CertificateTemplate,
        on_delete=models.PROTECT,
        related_name='certificates'
    )

    # Content snapshot (frozen at time of issue)
    content_data = models.JSONField(
        help_text="Snapshot of all data used to generate the certificate"
    )
    rendered_content = models.TextField(
        blank=True,
        help_text="Pre-rendered HTML/text content"
    )

    # Files
    pdf_file = models.FileField(
        upload_to='certificates/pdf/%Y/%m/',
        blank=True,
        null=True
    )
    qr_code_image = models.TextField(
        blank=True,
        help_text="Base64 encoded QR code image"
    )

    # Validity
    issued_date = models.DateField(default=timezone.localdate)
    valid_until = models.DateField(
        null=True,
        blank=True,
        help_text="Null means no expiry"
    )

    # Status
    is_valid = models.BooleanField(
        default=True,
        help_text="Can be set to False to revoke certificate"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='revoked_certificates'
    )
    revocation_reason = models.TextField(blank=True)

    # Audit
    issued_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='issued_certificates'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Verification stats
    verification_count = models.IntegerField(default=0)
    last_verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-issued_date', '-created_at']
        unique_together = [['template', 'certificate_number']]
        indexes = [
            models.Index(fields=['certificate_number']),
            models.Index(fields=['verification_code']),
            models.Index(fields=['student', 'template']),
            models.Index(fields=['is_valid', 'issued_date']),
        ]

    def __str__(self):
        return f"{self.certificate_number} - {self.student}"

    def save(self, *args, **kwargs):
        # Generate verification code if not set
        if not self.verification_code:
            self.verification_code = self._generate_verification_code()

        # Generate QR code if not set
        if not self.qr_code_image:
            self.qr_code_image = self._generate_qr_code()

        super().save(*args, **kwargs)

    def _generate_verification_code(self):
        """Generate unique verification hash"""
        data = f"{self.id}{self.certificate_number}{self.student_id}{timezone.now().isoformat()}"
        return hashlib.sha256(data.encode()).hexdigest()

    def _generate_qr_code(self):
        """Generate QR code image as base64"""
        verification_url = self.get_verification_url()

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=4,
        )
        qr.add_data(verification_url)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")

        # Convert to base64
        buffer = io.BytesIO()
        img.save(buffer, format='PNG')
        buffer.seek(0)
        return base64.b64encode(buffer.getvalue()).decode()

    def get_verification_url(self):
        """Get the full verification URL"""
        base_url = getattr(settings, 'CERTIFICATE_VERIFICATION_URL', 'https://school.example.com/verify')
        return f"{base_url}/{self.verification_code}"

    def verify(self):
        """
        FR46: Verify certificate authenticity

        Returns verification result with certificate details
        """
        self.verification_count += 1
        self.last_verified_at = timezone.now()
        self.save(update_fields=['verification_count', 'last_verified_at'])

        return {
            'is_valid': self.is_valid and (
                self.valid_until is None or self.valid_until >= timezone.now().date()
            ),
            'certificate_number': self.certificate_number,
            'certificate_type': self.template.certificate_type,
            'student_name': self.content_data.get('student_name', ''),
            'issued_date': self.issued_date.isoformat(),
            'valid_until': self.valid_until.isoformat() if self.valid_until else None,
            'is_revoked': not self.is_valid,
            'revocation_reason': self.revocation_reason if not self.is_valid else None,
        }

    def revoke(self, user, reason=""):
        """Revoke the certificate"""
        self.is_valid = False
        self.revoked_at = timezone.now()
        self.revoked_by = user
        self.revocation_reason = reason
        self.save(update_fields=[
            'is_valid', 'revoked_at', 'revoked_by', 'revocation_reason', 'updated_at'
        ])


# ==============================================================================
# CERTIFICATE VERIFICATION LOG
# ==============================================================================

class CertificateVerificationLog(models.Model):
    """
    Log all certificate verification attempts
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    certificate = models.ForeignKey(
        Certificate,
        on_delete=models.CASCADE,
        related_name='verification_logs'
    )

    # Verification details
    verified_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    verified_by_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    # Result
    verification_result = models.BooleanField()
    failure_reason = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ['-verified_at']
        indexes = [
            models.Index(fields=['certificate', '-verified_at']),
        ]

    def __str__(self):
        status = "Valid" if self.verification_result else "Invalid"
        return f"{self.certificate.certificate_number} - {status} at {self.verified_at}"


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def validate_number_format(number_format: str) -> None:
    """Raise ValueError unless `number_format` can be rendered and carries a sequence."""
    import string
    try:
        fields = [f for _, f, _, _ in string.Formatter().parse(number_format) if f is not None]
        if 'seq' not in fields:
            raise ValueError("number_format must contain {seq}")
        number_format.format(prefix='X', year=2000, seq=1)
    except (KeyError, IndexError, AttributeError):
        raise ValueError("number_format may only use {prefix}, {year} and {seq}")


def _sequence_regex(template: CertificateTemplate, year: int):
    """Regex that matches numbers rendered by the template format and captures `seq`."""
    import re
    import string
    pattern = ''
    for literal, field, _spec, _conv in string.Formatter().parse(template.number_format):
        pattern += re.escape(literal)
        if field == 'prefix':
            pattern += re.escape(template.number_prefix)
        elif field == 'year':
            pattern += re.escape(str(year))
        elif field == 'seq':
            pattern += r'(?P<seq>\d+)'
    return re.compile(f'^{pattern}$')


def generate_certificate_number(template: CertificateTemplate) -> str:
    """
    Generate next certificate number based on template format. The sequence
    is recovered from existing numbers by inverting the template's own
    format (custom formats included), so it never restarts at 1.
    """
    current_year = timezone.now().year

    try:
        regex = _sequence_regex(template, current_year)
    except Exception:
        regex = None

    last_seq = 0
    if regex is not None:
        numbers = Certificate.objects.filter(template=template).values_list(
            'certificate_number', flat=True
        )
        for number in numbers:
            match = regex.match(number)
            if match:
                last_seq = max(last_seq, int(match.group('seq')))

    # Format the certificate number
    return template.number_format.format(
        prefix=template.number_prefix,
        year=current_year,
        seq=last_seq + 1
    )


def create_certificate(
    student,
    template: CertificateTemplate,
    issued_by: User,
    additional_data: dict = None
) -> Certificate:
    """
    FR41-FR43: Create a new certificate for a student

    Args:
        student: Student model instance
        template: CertificateTemplate to use
        issued_by: User issuing the certificate
        additional_data: Extra data for certificate content

    Returns:
        Certificate instance
    """
    from datetime import timedelta

    # Gather all data for the certificate (from the real Student fields)
    section = student.current_section
    grade = section.grade if section else None
    parents = {p.relation: p for p in student.parents_list.all()}
    father = parents.get('father')
    mother = parents.get('mother')
    address = ', '.join(part for part in [
        student.address_line1, student.address_line2, student.city,
        student.state, student.postal_code,
    ] if part)
    content_data = {
        'student_name': f"{student.first_name} {student.last_name}",
        'student_id': str(student.id),
        'admission_number': student.admission_number,
        'date_of_birth': student.date_of_birth.isoformat() if student.date_of_birth else None,
        'gender': student.gender,
        'class': f"{grade.name} {section.name}".strip() if grade else None,
        'grade': grade.name if grade else None,
        'section': section.name if section else None,
        'father_name': f"{father.first_name} {father.last_name}".strip() if father else '',
        'mother_name': f"{mother.first_name} {mother.last_name}".strip() if mother else '',
        'address': address,
        'issued_date': timezone.now().date().isoformat(),
        'issued_by': issued_by.get_full_name() or issued_by.username,
        **(additional_data or {})
    }

    # Calculate validity
    valid_until = None
    if template.validity_days:
        valid_until = timezone.now().date() + timedelta(days=template.validity_days)

    # Generate certificate number
    certificate_number = generate_certificate_number(template)

    # Create the certificate
    certificate = Certificate.objects.create(
        certificate_number=certificate_number,
        student=student,
        template=template,
        content_data=content_data,
        issued_by=issued_by,
        valid_until=valid_until
    )

    return certificate
