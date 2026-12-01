"""
ID Cards App Models

Holds ID-card-specific extras only. School name/logo comes from
academics.SchoolSettings and theme color comes from config.ThemeConfig -
this app does not duplicate that data.
"""
import uuid

from django.conf import settings
from django.db import models

from tenants.models import TenantScopedModel


class IDCardSettings(TenantScopedModel):
    """
    Singleton model for ID-card-specific settings not covered by
    SchoolSettings: one row per school (organization).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    validity_text = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Text shown on the card indicating validity, e.g. 'Valid till March 2027'"
    )
    back_side_text = models.TextField(
        blank=True,
        default="",
        help_text="Rules/emergency-contact boilerplate printed on the back of the card. "
                  "Leave blank to skip printing a back side."
    )
    primary_color = models.CharField(
        max_length=7,
        blank=True,
        default="",
        help_text="Header/accent colour as #RRGGBB. Blank uses the default blue."
    )
    authority_signature = models.ImageField(
        upload_to='id_cards/signatures/',
        null=True,
        blank=True,
        help_text="Signature image for the issuing authority (e.g. Principal)"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ID Card Settings"
        verbose_name_plural = "ID Card Settings"
        constraints = [
            models.UniqueConstraint(fields=['organization'], name='idcard_settings_one_per_school'),
        ]

    def __str__(self):
        return "ID Card Settings"

    @classmethod
    def get_solo(cls, organization=None):
        """The school's settings row, created with defaults if absent."""
        obj = cls.all_objects.filter(organization=organization).first()
        if obj is None:
            obj = cls.all_objects.create(organization=organization)
        return obj


class IDCard(TenantScopedModel):
    """
    An issued ID card for a student. Created automatically at admission
    (see id_cards/signals.py). The PDF itself is still rendered on the fly by
    IDCardPDFGenerator; this row tracks the card's number and print lifecycle.
    """
    STATUS_READY = 'ready_to_print'
    STATUS_PRINTED = 'printed'
    STATUS_REPLACED = 'replaced'
    STATUS_REVOKED = 'revoked'
    STATUS_CHOICES = [
        (STATUS_READY, 'Ready to print'),
        (STATUS_PRINTED, 'Printed'),
        (STATUS_REPLACED, 'Replaced'),
        (STATUS_REVOKED, 'Revoked'),
    ]
    ACTIVE_STATUSES = (STATUS_READY, STATUS_PRINTED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey('academics.Student', on_delete=models.CASCADE, related_name='id_cards')
    card_number = models.CharField(max_length=40, help_text='Readable number, unique within a school, e.g. KAK-2026-0001')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_READY, db_index=True)

    issued_at = models.DateTimeField(auto_now_add=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    printed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    replaced_by = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='replaces'
    )
    print_count = models.PositiveIntegerField(default=0)

    # Snapshots taken when the card is issued
    academic_year = models.ForeignKey(
        'academics.AcademicYear', null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    section = models.ForeignKey(
        'academics.Section', null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )

    class Meta:
        ordering = ['-issued_at']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'card_number'], name='idcard_number_unique_per_school'),
            models.UniqueConstraint(
                fields=['student'],
                condition=models.Q(status__in=['ready_to_print', 'printed']),
                name='idcard_one_active_per_student',
            ),
        ]

    def __str__(self):
        return self.card_number
