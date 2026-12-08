"""
Health service layer. `medical_alert_summary` is consumed by the student alert
endpoint (academics) through a guarded import: keep name and signature.
"""
from .models import StudentHealthRecord


def _clean_list(value):
    return [x for x in (value or []) if isinstance(x, dict)]


def alert_items(record):
    """Short alert strings: severe allergies and conditions flagged alert=true."""
    items = []
    for a in _clean_list(record.allergies):
        if a.get('severity') == 'severe' and a.get('name'):
            items.append(f"Severe allergy: {a['name']}")
    for c in _clean_list(record.conditions):
        if c.get('alert') and c.get('name'):
            items.append(c['name'])
    return items


def medical_alert_summary(student):
    """None, or {'summary': 'Severe allergy: peanuts; Asthma'}. At most ONE
    query, safe when no record exists. No medication detail. `student` may be a
    Student or a student id."""
    student_id = getattr(student, 'pk', student)
    org_id = getattr(student, 'organization_id', None)
    qs = StudentHealthRecord.all_objects.filter(student_id=student_id)
    if org_id is not None:
        qs = qs.filter(organization_id=org_id)
    record = qs.only('allergies', 'conditions').first()
    if record is None:
        return None
    items = alert_items(record)
    if not items:
        return None
    return {'summary': '; '.join(items)}


def parent_contacts(student):
    """[{name, relation, phone, alternate_phone}] primary guardian first."""
    from django.utils import timezone

    from academics.models import StudentParent
    today = timezone.localdate()
    links = StudentParent.objects.filter(
        student=student, parent__is_active=True).select_related('parent')
    ordered = sorted(links, key=lambda l: (not l.is_primary, str(l.created_at)))
    out = []
    for link in ordered:
        ended = getattr(link, 'end_date', None)
        if ended is not None and ended <= today:
            continue  # a link ending in the future is still a current guardian
        p = link.parent
        out.append({
            'name': f'{p.first_name} {p.last_name}'.strip(), 'relation': p.relation,
            'phone': p.phone, 'alternate_phone': p.alternate_phone,
            'is_primary': link.is_primary,
        })
    return out


def emergency_card(student):
    """Everything a person needs in an emergency (no insurance, no internal notes,
    no medication)."""
    record = StudentHealthRecord.all_objects.filter(student=student).first()
    section = student.current_section
    card = {
        'student_id': str(student.id),
        'name': f'{student.first_name} {student.last_name}'.strip(),
        'class': f'{section.grade.name} {section.name}' if section else '',
        'blood_group': student.blood_group,
        'allergies': [], 'conditions': [],
        'emergency_doctor_name': '', 'emergency_doctor_phone': '',
        'preferred_hospital': '', 'emergency_instructions': '',
        'parent_consent_to_treat': False, 'has_record': record is not None,
        'parents': parent_contacts(student),
    }
    if record is not None:
        card.update({
            'allergies': _clean_list(record.allergies),
            'conditions': _clean_list(record.conditions),
            'emergency_doctor_name': record.emergency_doctor_name,
            'emergency_doctor_phone': record.emergency_doctor_phone,
            'preferred_hospital': record.preferred_hospital,
            'emergency_instructions': record.emergency_instructions,
            'parent_consent_to_treat': record.parent_consent_to_treat,
        })
    return card
