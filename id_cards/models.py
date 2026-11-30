"""
ID Cards App Models

Holds ID-card-specific extras only. School name/logo comes from
academics.SchoolSettings and theme color comes from config.ThemeConfig -
this app does not duplicate that data.
"""
import uuid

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
