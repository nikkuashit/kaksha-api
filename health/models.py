"""
Student basic health record (PRD FR147-FR150).

THIS IS CHILDREN'S HEALTH DATA: the most sensitive data in the product.

Storage limits, read before extending:

* NOT ENCRYPTED AT REST. The deployment is SQLite on shared hosting, so
  field-level encryption is not available. The protections are access
  control (see health/access.py), tenant isolation, audit logging of every
  non-parent read and every write, and DATA MINIMISATION.
* Deliberately NOT stored: diagnoses or clinical notes, lab/test reports, doctor
  prescriptions or reports (no file fields), medical history narratives,
  insurance policy numbers (only a short free-text note), anything about
  mental health. Sick-bay visits are a complaint and an action taken, not
  a clinical record. Screenings keep a category result + short note only.
* The audit trail never contains health values, only which fields changed.
* Blood group is NOT duplicated here: it lives on academics.Student.
"""
import uuid

from django.conf import settings
from django.db import models

from tenants.models import TenantScopedModel

SEVERITY_CHOICES = ('mild', 'moderate', 'severe')


class StudentHealthRecord(TenantScopedModel):
    """One per student. JSON list shapes are validated in health/serializers.py:

    allergies:          [{name, severity: mild|moderate|severe, reaction, note}]
    conditions:         [{name, note, alert: bool}]  (alert = staff must act)
    regular_medication: [{name, dose, timing, note}]
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.OneToOneField(
        'academics.Student', on_delete=models.CASCADE, related_name='health_record')

    allergies = models.JSONField(default=list, blank=True)
    conditions = models.JSONField(default=list, blank=True)
    regular_medication = models.JSONField(default=list, blank=True)
    dietary_notes = models.TextField(blank=True)
    vision_hearing_notes = models.TextField(blank=True)

    emergency_doctor_name = models.CharField(max_length=100, blank=True)
    emergency_doctor_phone = models.CharField(max_length=20, blank=True)
    preferred_hospital = models.CharField(max_length=150, blank=True)
    insurance_note = models.CharField(max_length=300, blank=True)
    emergency_instructions = models.TextField(blank=True)

    parent_consent_to_treat = models.BooleanField(default=False)
    consent_recorded_on = models.DateField(null=True, blank=True)

    # Internal: never shown to parents or teachers.
    notes_for_staff = models.TextField(blank=True)

    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    verified_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    submitted_by_parent = models.BooleanField(default=False)
    last_parent_update_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['organization', 'submitted_by_parent'])]

    def __str__(self):
        return f'Health record {self.id}'  # no personal data in strings/logs


class VaccinationRecord(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        'academics.Student', on_delete=models.CASCADE, related_name='vaccinations')
    vaccine_name = models.CharField(max_length=100)
    dose_number = models.PositiveSmallIntegerField(default=1)
    date_given = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)       # when THIS (not yet given) dose is due
    next_due_date = models.DateField(null=True, blank=True)  # when the NEXT dose after this one is due
    note = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date_given', 'due_date', 'vaccine_name']
        indexes = [models.Index(fields=['organization', 'due_date'])]

    def __str__(self):
        return 'Vaccination record'  # no health detail in strings/logs


class SickBayVisit(TenantScopedModel):
    """A note that a child visited the sick bay. No diagnosis fields."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        'academics.Student', on_delete=models.CASCADE, related_name='sickbay_visits')
    visited_at = models.DateTimeField()
    complaint = models.CharField(max_length=300)
    action_taken = models.CharField(max_length=300, blank=True)
    parent_informed = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-visited_at']

    def __str__(self):
        return f'Sick-bay visit {self.visited_at:%Y-%m-%d}'


SCREENING_TYPES = ('vision', 'hearing', 'dental', 'growth', 'general', 'other')
SCREENING_RESULTS = ('normal', 'needs_followup', 'referred')


class HealthScreening(TenantScopedModel):
    """A routine school screening (vision, hearing, dental, height/weight...).
    The result is a category plus a short note, NOT a clinical report."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        'academics.Student', on_delete=models.CASCADE, related_name='health_screenings')
    screening_type = models.CharField(max_length=20)
    screened_on = models.DateField()
    result = models.CharField(max_length=20, default='normal')
    result_note = models.CharField(max_length=300, blank=True)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    weight_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-screened_on', '-created_at']
        indexes = [models.Index(fields=['organization', 'student', 'screened_on'])]

    def __str__(self):
        return 'Health screening'  # no health detail in strings/logs
