"""notify_parents_on_absent decides whether an absence push goes to parents."""
import pytest
from django.utils import timezone

from academics.models import Attendance, AttendanceSettings
from notifications import signals
from .health_helpers import *  # noqa

TODAY = timezone.localdate()


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(signals.FCMService, 'is_available', staticmethod(lambda: True))
    monkeypatch.setattr(signals, 'get_parent_device_tokens', lambda student: ['tok'])
    monkeypatch.setattr(signals, 'send_absence_notification',
                        lambda **kw: calls.append(kw) or {'success_count': 1})
    return calls


def absent(org, student, section):
    return Attendance.objects.create(student=student, section=section, academic_year=section.academic_year,
                                     date=TODAY, status='absent')


@pytest.fixture
def pupil(org_a):
    section = make_section(org_a)
    return org_a, make_student(org_a, section), section


def test_notice_sent_when_enabled(pupil, sent):
    org, st, sec = pupil
    AttendanceSettings.all_objects.create(organization=org, notify_parents_on_absent=True)
    absent(org, st, sec)
    assert len(sent) == 1


def test_notice_not_sent_when_disabled(pupil, sent):
    org, st, sec = pupil
    AttendanceSettings.all_objects.create(organization=org, notify_parents_on_absent=False)
    absent(org, st, sec)
    assert sent == []


def test_school_without_settings_row_keeps_legacy_behaviour(pupil, sent):
    org, st, sec = pupil
    assert not AttendanceSettings.all_objects.filter(organization=org).exists()
    absent(org, st, sec)
    assert len(sent) == 1


def test_setting_is_per_school(pupil, org_b, sent):
    org, st, sec = pupil
    AttendanceSettings.all_objects.create(organization=org, notify_parents_on_absent=False)
    AttendanceSettings.all_objects.create(organization=org_b, notify_parents_on_absent=True)
    absent(org, st, sec)
    assert sent == []  # school B's setting does not leak into school A


def test_present_never_notifies(pupil, sent):
    org, st, sec = pupil
    AttendanceSettings.all_objects.create(organization=org, notify_parents_on_absent=True)
    Attendance.objects.create(student=st, section=sec, academic_year=sec.academic_year, date=TODAY, status='present')
    assert sent == []


def test_admin_toggle_roundtrip(pupil, make_client):
    org, _, _ = pupil
    c = make_client(org, 'school_admin')
    r = c.patch('/academics/attendance-settings/current/', {'notify_parents_on_absent': True}, format='json')
    assert r.status_code == 200 and r.data['notify_parents_on_absent'] is True
    assert AttendanceSettings.all_objects.get(organization=org).notify_parents_on_absent is True
