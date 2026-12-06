"""Visitor hosts are told when a visitor arrives, and parents are told when a
section's exams are published in bulk."""
from datetime import date
from decimal import Decimal

import pytest

from academics.models import Exam, ExamType, StudentEnrollment
from notifications.models import Notification
from visitors.models import Visitor, VisitorPass, VisitorPurpose

from .acad_people_helpers import link, make_parent, make_section, make_student, make_subject
from .ops_a_helpers import make_employee


@pytest.mark.django_db
def test_notify_host_creates_a_notification_for_the_host_only(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    host = make_employee(org_a, user=staff.user)
    other = make_client(org_a, 'school_staff')
    visitor = Visitor.all_objects.create(
        name='Mr Visitor', phone='9876543210', id_proof_type='aadhaar', id_proof_number='1234', organization=org_a)
    purpose = VisitorPurpose.all_objects.create(organization=org_a, name='Meeting', category='guest')
    vpass = VisitorPass.objects.create(visitor=visitor, purpose=purpose, host=host)

    vpass.notify_host()

    vpass.refresh_from_db()
    assert vpass.host_notified is True
    assert vpass.host_notification_time is not None
    rows = Notification.objects.filter(related_model='visitors.VisitorPass')
    assert rows.count() == 1
    assert rows.first().user_id == staff.user.id
    assert 'Mr Visitor' in rows.first().body
    assert not Notification.objects.filter(user=other.user).exists()


@pytest.mark.django_db
def test_notify_host_without_a_host_does_not_crash_or_claim_it_notified(org_a):
    visitor = Visitor.all_objects.create(
        name='No Host', phone='9876543211', id_proof_type='aadhaar', id_proof_number='5678', organization=org_a)
    purpose = VisitorPurpose.all_objects.create(organization=org_a, name='Walk-in', category='guest')
    vpass = VisitorPass.objects.create(visitor=visitor, purpose=purpose)
    vpass.notify_host()
    vpass.refresh_from_db()
    assert vpass.host_notified is False
    assert Notification.objects.count() == 0


@pytest.mark.django_db
def test_bulk_publish_notifies_only_the_parents_of_that_section(org_a, make_client):
    pc = make_client(org_a, 'parent')
    par = make_parent(org_a, profile=pc.profile)
    child = make_student(org_a)
    link(child, par)
    StudentEnrollment.objects.create(
        student=child, grade=child.current_section.grade, section=child.current_section,
        academic_year=child.academic_year, is_current=True, enrolled_date=date(2026, 1, 1))
    outsider_client = make_client(org_a, 'parent')
    outsider = make_parent(org_a, profile=outsider_client.profile)
    other_child = make_student(org_a, section=make_section(org_a, year=child.academic_year, name='B'))  # another section, same year
    link(other_child, outsider)

    et = ExamType.all_objects.create(organization=org_a, name='Term', code='TERM')
    Exam.objects.create(
        name='Maths', exam_type=et, subject=make_subject(org_a), section=child.current_section,
        academic_year=child.academic_year, exam_date=date(2026, 1, 10),
        max_marks=Decimal('100'), passing_marks=Decimal('33'), is_published=False)

    admin = make_client(org_a, 'school_admin')
    r = admin.post('/academics/exams/bulk_publish/', {'section_id': str(child.current_section.id)}, format='json')
    assert r.status_code == 200, r.content
    assert r.data['count'] == 1

    mine = Notification.objects.filter(user=pc.user, event_type='exam_published')
    assert mine.count() == 1
    assert not Notification.objects.filter(user=outsider_client.user).exists()
