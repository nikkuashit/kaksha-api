"""
India-specific compliance models.

* StudentStatutoryProfile - UDISE+-style fields that the core Student model does
  not carry (social category, religion, mother tongue, disability, BPL, RTE,
  previous school). Kept in a 1:1 side table so the Student model is untouched.
  The FULL Aadhaar number is deliberately NOT stored: only its last 4 digits, and only with a recorded consent
  (see ``aadhaar_last4`` / ``id_consent``). RTE status lives in welfare.StudentCategory (``is_rte`` here is legacy).
* CoScholasticGrade - CBSE-style co-scholastic grades (A-E) per term.
* CertificateSeries / IssuedCertificate - the TC / CC numbering register.
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from tenants.models import TenantScopedModel


class StudentStatutoryProfile(TenantScopedModel):
    CONSENT_SOURCES = [('admission_form', 'Admission form'), ('paper', 'Signed paper form'), ('other', 'Other')]
    SOCIAL_CATEGORY_CHOICES = [
        ('general', 'General'), ('sc', 'SC'), ('st', 'ST'), ('obc', 'OBC'),
        ('ews', 'EWS'), ('other', 'Other'),
    ]
    DISABILITY_CHOICES = [
        ('none', 'None'), ('visual', 'Visual impairment'), ('hearing', 'Hearing impairment'),
        ('locomotor', 'Locomotor disability'), ('intellectual', 'Intellectual disability'),
        ('learning', 'Specific learning disability'), ('autism', 'Autism spectrum'),
        ('speech', 'Speech and language'), ('multiple', 'Multiple disabilities'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.OneToOneField(
        'academics.Student', on_delete=models.CASCADE, related_name='statutory_profile')
    social_category = models.CharField(max_length=10, choices=SOCIAL_CATEGORY_CHOICES, blank=True)
    religion = models.CharField(max_length=50, blank=True)
    mother_tongue = models.CharField(max_length=50, blank=True)
    disability = models.CharField(max_length=20, choices=DISABILITY_CHOICES, default='none')
    is_bpl = models.BooleanField(default=False, help_text='Below poverty line family')
    is_rte = models.BooleanField(default=False, help_text='Admitted under RTE 25% quota')
    previous_school = models.CharField(max_length=255, blank=True)
    # ID number, last 4 digits ONLY, kept only while a consent is on record (DPDP: a child's data needs a parent's consent).
    aadhaar_last4 = models.CharField(max_length=4, blank=True, help_text='Last 4 digits only; the full number is never stored')
    id_consent = models.BooleanField(default=False)
    id_consent_on = models.DateField(null=True, blank=True)
    id_consent_source = models.CharField(max_length=20, blank=True, choices=CONSENT_SOURCES)
    id_consent_withdrawn_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Statutory profile of {self.student_id}'


class CoScholasticGrade(TenantScopedModel):
    GRADE_CHOICES = [(g, g) for g in 'ABCDE']

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        'academics.Student', on_delete=models.CASCADE, related_name='co_scholastic_grades')
    academic_year = models.ForeignKey(
        'academics.AcademicYear', on_delete=models.CASCADE, related_name='co_scholastic_grades')
    term = models.CharField(max_length=100, help_text='Same text as the report card term')
    area = models.CharField(max_length=100, help_text='e.g. Work Education, Art Education')
    grade = models.CharField(max_length=1, choices=GRADE_CHOICES)
    remarks = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [['student', 'academic_year', 'term', 'area']]
        ordering = ['area']

    def __str__(self):
        return f'{self.area}: {self.grade}'


class CertificateSeries(TenantScopedModel):
    """One gap-free counter per school + certificate type + academic year."""
    TYPE_CHOICES = [('tc', 'Transfer Certificate'), ('cc', 'Character Certificate')]
    DEFAULT_PREFIX = {'tc': 'TC', 'cc': 'CC'}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cert_type = models.CharField(max_length=2, choices=TYPE_CHOICES)
    academic_year = models.ForeignKey(
        'academics.AcademicYear', on_delete=models.CASCADE, related_name='certificate_series')
    prefix = models.CharField(max_length=10)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [['organization', 'cert_type', 'academic_year']]


class IssuedCertificate(TenantScopedModel):
    """
    One row in the TC / CC register. Immutable once issued: the only permitted
    change is cancellation (see ``cancel``). Corrections are made by cancelling
    and issuing a duplicate, which receives its own register number.
    """
    TYPE_CHOICES = CertificateSeries.TYPE_CHOICES
    STATUS_CHOICES = [('issued', 'Issued'), ('cancelled', 'Cancelled')]
    CANCEL_FIELDS = {'status', 'cancelled_at', 'cancelled_by', 'cancel_reason', 'updated_at'}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cert_type = models.CharField(max_length=2, choices=TYPE_CHOICES)
    series = models.ForeignKey(CertificateSeries, on_delete=models.PROTECT, related_name='certificates')
    serial = models.PositiveIntegerField()
    number = models.CharField(max_length=60)
    academic_year = models.ForeignKey(
        'academics.AcademicYear', on_delete=models.PROTECT, related_name='issued_certificates')
    student = models.ForeignKey(
        'academics.Student', on_delete=models.PROTECT, related_name='issued_certificates')
    issue_date = models.DateField()
    reason = models.CharField(max_length=255, blank=True)
    last_class = models.CharField(max_length=100, blank=True)
    conduct = models.CharField(max_length=100, default='Good')
    remarks = models.TextField(blank=True)

    is_duplicate = models.BooleanField(default=False)
    duplicate_of = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='duplicates')

    dues_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    dues_acknowledged = models.BooleanField(default=False)

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='issued')
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    cancel_reason = models.CharField(max_length=255, blank=True)

    # What a TC issue changed on the student/enrolment, so cancelling can restore it exactly.
    transfer_snapshot = models.JSONField(default=dict, blank=True)

    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'number'], name='uniq_cert_number_per_school'),
            models.UniqueConstraint(fields=['series', 'serial'], name='uniq_cert_serial_per_series'),
        ]
        indexes = [models.Index(fields=['organization', 'cert_type', 'status'])]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = kwargs.get('update_fields')
            if not getattr(self, '_cancelling', False) or fields is None or not set(fields) <= self.CANCEL_FIELDS:
                raise PermissionError('An issued certificate cannot be modified; cancel and reissue a duplicate.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError('Register entries cannot be deleted; cancel the certificate instead.')

    def cancel(self, user, reason):
        if self.status == 'cancelled':
            raise ValueError('Already cancelled.')
        self.status = 'cancelled'
        self.cancelled_at = timezone.now()
        self.cancelled_by = user if getattr(user, 'is_authenticated', False) else None
        self.cancel_reason = reason
        self._cancelling = True
        try:
            self.save(update_fields=['status', 'cancelled_at', 'cancelled_by', 'cancel_reason', 'updated_at'])
        finally:
            self._cancelling = False
