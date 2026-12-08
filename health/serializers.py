"""Validation (input) and role-aware shaping (output) for health data."""
import re

from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers

from .models import SEVERITY_CHOICES, SickBayVisit, StudentHealthRecord, VaccinationRecord

MAX_LIST = 20
PHONE_RE = re.compile(r'^\+?[0-9][0-9 \-()]{5,18}$')


class CleanCharField(serializers.CharField):
    """Strips HTML tags and surrounding whitespace before length validation."""

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        cleaned = strip_tags(value).strip()
        if not cleaned and value.strip() and not self.allow_blank:
            self.fail('blank')  # HTML-only input such as "<b></b>" is blank once sanitised
        return cleaned


def _clean(max_length, **kw):
    kw.setdefault('required', False)
    kw.setdefault('allow_blank', True)
    return CleanCharField(max_length=max_length, **kw)


def validate_phone(value):
    if value and not PHONE_RE.match(value):
        raise serializers.ValidationError('Enter a valid phone number.')
    return value


class AllergySerializer(serializers.Serializer):
    name = _clean(100, allow_blank=False, required=True)
    severity = serializers.ChoiceField(choices=SEVERITY_CHOICES)
    reaction = _clean(200)
    note = _clean(300)


class ConditionSerializer(serializers.Serializer):
    name = _clean(100, allow_blank=False, required=True)
    note = _clean(300)
    alert = serializers.BooleanField(required=False, default=False)


class MedicationSerializer(serializers.Serializer):
    name = _clean(100, allow_blank=False, required=True)
    dose = _clean(100)
    timing = _clean(100)
    note = _clean(300)


class HealthRecordWriteSerializer(serializers.ModelSerializer):
    """Parent-editable subset. Admins use the subclass below."""
    allergies = AllergySerializer(many=True, required=False, max_length=MAX_LIST)
    conditions = ConditionSerializer(many=True, required=False, max_length=MAX_LIST)
    regular_medication = MedicationSerializer(many=True, required=False, max_length=MAX_LIST)
    dietary_notes = _clean(1000)
    vision_hearing_notes = _clean(1000)
    emergency_doctor_name = _clean(100)
    emergency_doctor_phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    preferred_hospital = _clean(150)
    insurance_note = _clean(300)
    emergency_instructions = _clean(1000)

    PARENT_FIELDS = (
        'allergies', 'conditions', 'regular_medication', 'dietary_notes',
        'vision_hearing_notes', 'emergency_doctor_name', 'emergency_doctor_phone',
        'preferred_hospital', 'insurance_note', 'emergency_instructions',
        'parent_consent_to_treat',
    )

    class Meta:
        model = StudentHealthRecord
        fields = (
            'allergies', 'conditions', 'regular_medication', 'dietary_notes',
            'vision_hearing_notes', 'emergency_doctor_name', 'emergency_doctor_phone',
            'preferred_hospital', 'insurance_note', 'emergency_instructions',
            'parent_consent_to_treat',
        )

    # Nested serializers inherit partial=True from a PATCH, which would let an
    # entry without a name through: enforce the required keys explicitly.
    @staticmethod
    def _require(items, keys):
        for item in items:
            for key in keys:
                if not item.get(key):
                    raise serializers.ValidationError(f'Each entry needs "{key}".')
        return items

    def validate_allergies(self, value):
        return self._require(value, ('name', 'severity'))

    def validate_conditions(self, value):
        return self._require(value, ('name',))

    def validate_regular_medication(self, value):
        return self._require(value, ('name',))

    def validate_emergency_doctor_phone(self, value):
        return validate_phone(value)

    def validate(self, attrs):
        # Reject unknown / forbidden keys instead of silently ignoring them, so a
        # parent sending notes_for_staff or verified_at learns it is not allowed.
        unknown = set(getattr(self, 'initial_data', {}).keys()) - set(self.fields.keys())
        if unknown:
            raise serializers.ValidationError(
                {k: 'This field cannot be set.' for k in sorted(unknown)})
        return attrs


class AdminHealthRecordWriteSerializer(HealthRecordWriteSerializer):
    notes_for_staff = _clean(2000)

    class Meta(HealthRecordWriteSerializer.Meta):
        fields = HealthRecordWriteSerializer.Meta.fields + (
            'notes_for_staff', 'consent_recorded_on')


class VaccinationSerializer(serializers.ModelSerializer):
    vaccine_name = _clean(100, allow_blank=False, required=True)
    note = _clean(300)

    class Meta:
        model = VaccinationRecord
        fields = ('id', 'vaccine_name', 'dose_number', 'date_given', 'due_date', 'next_due_date', 'note', 'created_at')
        read_only_fields = ('id', 'created_at')

    def validate_dose_number(self, value):
        if value < 1 or value > 20:
            raise serializers.ValidationError('Dose number must be between 1 and 20.')
        return value

    def validate(self, attrs):
        if self.partial and self.instance is not None:
            merged = {k: attrs.get(k, getattr(self.instance, k)) for k in ('date_given', 'due_date')}
        else:
            merged = attrs
        if not merged.get('date_given') and not merged.get('due_date'):
            raise serializers.ValidationError('Give either date_given or due_date.')
        given = attrs.get('date_given')
        if given and given > timezone.localdate():
            raise serializers.ValidationError({'date_given': 'Cannot be in the future.'})
        return attrs


class SickBayVisitSerializer(serializers.ModelSerializer):
    complaint = _clean(300, allow_blank=False, required=True)
    action_taken = _clean(300)
    visited_at = serializers.DateTimeField(required=False)

    class Meta:
        model = SickBayVisit
        fields = ('id', 'visited_at', 'complaint', 'action_taken', 'parent_informed', 'created_at')
        read_only_fields = ('id', 'created_at')


# --------------------------------------------------------------------------
# Output shapes
# --------------------------------------------------------------------------

EMPTY = {
    'allergies': [], 'conditions': [], 'regular_medication': [], 'dietary_notes': '',
    'vision_hearing_notes': '', 'emergency_doctor_name': '', 'emergency_doctor_phone': '',
    'preferred_hospital': '', 'insurance_note': '', 'emergency_instructions': '',
    'parent_consent_to_treat': False, 'consent_recorded_on': None,
}


def _base(student, record):
    data = {k: getattr(record, k) for k in EMPTY} if record else dict(EMPTY)
    data['student_id'] = str(student.id)
    data['blood_group'] = student.blood_group  # read-only, lives on Student
    data['has_record'] = record is not None
    return data


def _status(record):
    return {
        'verified': bool(record and record.verified_at),
        'verified_at': record.verified_at if record else None,
        'submitted_by_parent': bool(record and record.submitted_by_parent),
        'last_parent_update_at': record.last_parent_update_at if record else None,
        'needs_verification': bool(record and record.submitted_by_parent and not record.verified_at),
    }


def full_shape(student, record):
    data = _base(student, record)
    data.update(_status(record))
    data['notes_for_staff'] = record.notes_for_staff if record else ''
    data['updated_at'] = record.updated_at if record else None
    data['verified_by_name'] = (
        (record.verified_by.get_full_name() or record.verified_by.username)
        if record and record.verified_by_id else '')
    return data


def parent_shape(student, record):
    """Everything the parent submitted plus status. No internal notes, and not
    who verified."""
    data = _base(student, record)
    data.update(_status(record))
    return data


def summary_shape(student, record, parents):
    """Teacher view: severe allergies, action conditions, emergency instructions,
    emergency contact, consent flag. NOT insurance, internal notes, medication."""
    from .services import _clean_list
    allergies = [
        {'name': a.get('name', ''), 'severity': 'severe', 'reaction': a.get('reaction', '')}
        for a in _clean_list(record.allergies if record else [])
        if a.get('severity') == 'severe'
    ]
    conditions = [
        {'name': c.get('name', ''), 'note': c.get('note', '')}
        for c in _clean_list(record.conditions if record else []) if c.get('alert')
    ]
    return {
        'student_id': str(student.id),
        'level': 'summary',
        'has_record': record is not None,
        'blood_group': student.blood_group,
        'severe_allergies': allergies,
        'conditions_needing_action': conditions,
        'emergency_instructions': record.emergency_instructions if record else '',
        'emergency_doctor_name': record.emergency_doctor_name if record else '',
        'emergency_doctor_phone': record.emergency_doctor_phone if record else '',
        'parent_contacts': [
            {'name': p['name'], 'relation': p['relation'], 'phone': p['phone']} for p in parents[:2]
        ],
        'parent_consent_to_treat': record.parent_consent_to_treat if record else False,
    }
