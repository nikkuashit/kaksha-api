"""Builders for tests/bugfix/test_health_*.py."""
from datetime import date, timedelta

from academics.models import ClassTeacher, SubjectTeacher
from health.models import StudentHealthRecord

from .acad_people_helpers import *  # noqa


def parent_client(org, make_client, student, **link_kw):
    c = make_client(org, 'parent')
    p = make_parent(org, profile=c.profile)
    ln = link(student, p)
    for k, v in link_kw.items():
        setattr(ln, k, v)
    if link_kw:
        ln.save()
    c.parent, c.link = p, ln
    return c


def teacher_client(org, make_client, section=None, subject_for=None, class_teacher_for=None):
    c = make_client(org, 'school_staff')
    if class_teacher_for is not None:
        class_teacher_for.class_teacher = c.profile
        class_teacher_for.save()
    if subject_for is not None:
        SubjectTeacher.objects.create(
            section=subject_for, subject=make_subject(org), teacher=c.profile,
            academic_year=subject_for.academic_year)
    return c


def full_record(student, **kw):
    data = dict(
        allergies=[{'name': 'Peanuts', 'severity': 'severe', 'reaction': 'Anaphylaxis', 'note': ''},
                   {'name': 'Dust', 'severity': 'mild', 'reaction': 'Sneezing', 'note': ''}],
        conditions=[{'name': 'Asthma', 'note': 'Inhaler in bag', 'alert': True},
                    {'name': 'Eczema', 'note': '', 'alert': False}],
        regular_medication=[{'name': 'SecretMed', 'dose': '5ml', 'timing': 'morning', 'note': ''}],
        insurance_note='POLICY-INS-777', notes_for_staff='INTERNAL-NOTE-XYZ',
        emergency_doctor_name='Dr Rao', emergency_doctor_phone='9876543210',
        emergency_instructions='Use the epipen', parent_consent_to_treat=True,
    )
    data.update(kw)
    return StudentHealthRecord.objects.create(organization=student.organization, student=student, **data)
