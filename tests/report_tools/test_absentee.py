import pytest

from tests.report_tools.conftest import day, make_school, make_student, mark


def _get(client, **params):
    return client.get('/report-tools/absentee/', params)


@pytest.fixture
def cohort(school_a):
    """Ann: absent 3 of 10 (streak of 3). Ben: absent 1 of 10. Cy: no marks."""
    org, ay, sec = school_a
    ann, ben, cy = (make_student(org, ay, sec, i, first_name=n) for i, n in enumerate(['Ann', 'Ben', 'Cy']))
    for i in range(10):
        mark(ann, ay, sec, day(i + 1), 'absent' if i in (2, 3, 4) else 'present')
        mark(ben, ay, sec, day(i + 1), 'absent' if i == 7 else 'present')
    return org, ay, sec, ann, ben, cy


def test_daily_mode_counts_streaks_and_chronic(org_a, make_client, cohort):
    org, ay, sec, ann, ben, cy = cohort
    res = _get(make_client(org_a, 'school_staff'), date_from=day(15).isoformat(), date_to=day(0).isoformat(),
               threshold_percent=25, threshold_days=0)
    assert res.status_code == 200
    rows = {r['name'].split()[0]: r for r in res.data['results']}
    assert rows['Ann']['absent_days'] == 3 and rows['Ann']['marked_days'] == 10
    assert rows['Ann']['attendance_percent'] == 70.0
    assert rows['Ann']['longest_streak'] == 3 and rows['Ann']['current_streak'] == 0
    assert rows['Ben']['longest_streak'] == 1
    assert rows['Cy']['marked_days'] == 0 and not rows['Cy']['is_chronic']
    assert [r['name'].split()[0] for r in res.data['chronic_students']] == ['Ann']
    assert res.data['results'][0]['name'].startswith('Ann')


def test_threshold_params_and_days_rule(org_a, make_client, cohort):
    c = make_client(org_a, 'school_admin')
    base = dict(date_from=day(15).isoformat(), date_to=day(0).isoformat())
    both = _get(c, threshold_percent=10, threshold_days=0, **base).data['chronic_students']
    assert {r['name'].split()[0] for r in both} == {'Ann', 'Ben'}
    by_days = _get(c, threshold_percent=0, threshold_days=3, **base).data['chronic_students']
    assert [r['name'].split()[0] for r in by_days] == ['Ann']
    none = _get(c, threshold_percent=0, threshold_days=0, **base).data['chronic_students']
    assert none == []
    only = _get(c, threshold_percent=10, threshold_days=0, chronic_only='1', **base).data['results']
    assert len(only) == 2


def test_school_setting_is_default_and_settable(org_a, make_client, cohort):
    admin = make_client(org_a, 'school_admin')
    base = dict(date_from=day(15).isoformat(), date_to=day(0).isoformat())
    assert admin.get('/report-tools/absentee/settings/').data['chronic_percent'] == '10.00'
    r = admin.put('/report-tools/absentee/settings/', {'chronic_percent': 25, 'chronic_days': 0}, format='json')
    assert r.status_code == 200
    assert [x['name'].split()[0] for x in _get(admin, **base).data['chronic_students']] == ['Ann']
    teacher = make_client(org_a, 'school_staff')
    assert teacher.put('/report-tools/absentee/settings/', {'chronic_percent': 1}, format='json').status_code == 403
    assert teacher.get('/report-tools/absentee/settings/').status_code == 200


def test_min_marked_days_protects_small_samples(org_a, make_client, school_a):
    org, ay, sec = school_a
    s = make_student(org, ay, sec, 1)
    mark(s, ay, sec, day(1), 'absent')
    c = make_client(org_a, 'school_admin')
    assert _get(c).data['chronic_students'] == []
    assert len(_get(c, min_days=1).data['chronic_students']) == 1


def test_period_mode_uses_derive_day_status(org_a, make_client, school_a, periods, period_mode):
    org, ay, sec = school_a
    s = make_student(org, ay, sec, 1)
    # day 1: 1 of 4 periods present (25% < 50%) -> partial; day 2: 0 of 4 -> absent; day 3: 3 of 4 -> present
    for d, flags in ((1, [1, 0, 0, 0]), (2, [0, 0, 0, 0]), (3, [1, 1, 1, 0])):
        for p, f in zip(periods, flags):
            mark(s, ay, sec, day(d), 'present' if f else 'absent', period=p)
    r = _get(make_client(org_a, 'school_admin'), min_days=1, threshold_percent=0, threshold_days=1,
             date_from=day(5).isoformat(), date_to=day(0).isoformat())
    row = r.data['results'][0]
    assert r.data['mode'] == 'period'
    assert (row['marked_days'], row['absent_days'], row['partial_days'], row['present_days']) == (3, 1, 1, 1)
    assert row['is_chronic'] and row['longest_streak'] == 1


def test_section_filter_and_validation(org_a, make_client, school_a):
    org, ay, sec = school_a
    from academics.models import Section
    other = Section.objects.create(grade=sec.grade, name='B', academic_year=ay)
    make_student(org, ay, sec, 1)
    make_student(org, ay, other, 2)
    c = make_client(org_a, 'school_admin')
    assert len(_get(c, section=str(other.id)).data['results']) == 1
    assert _get(c, section='nope').status_code == 400
    assert _get(c, date_from='2026-02-01', date_to='2026-01-01').status_code == 400
    assert _get(c, threshold_percent=500).status_code == 400


def test_roles_and_tenant_isolation(org_a, org_b, make_client, school_a):
    org, ay, sec = school_a
    s = make_student(org, ay, sec, 1)
    assert _get(make_client(org_a, 'parent')).status_code == 403
    assert _get(make_client(org_a, 'student')).status_code == 403
    b_admin = make_client(org_b, 'school_admin')
    assert _get(b_admin).data['results'] == []
    assert _get(b_admin, section=str(sec.id)).data['results'] == []
    assert _get(make_client(org_a, 'school_admin', header_org=org_b)).status_code == 403
    assert b_admin.get(f'/report-tools/absentee/student/{s.id}/').status_code == 404


def test_student_flag_and_today_banner(org_a, make_client, cohort):
    org, ay, sec, ann, ben, cy = cohort
    admin = make_client(org_a, 'school_admin')
    flag = admin.get(f'/report-tools/absentee/student/{ann.id}/').data
    assert flag['chronic'] and flag['absent_days'] == 3
    assert not admin.get(f'/report-tools/absentee/student/{cy.id}/').data['chronic']
    summary = admin.get('/report-tools/chronic-summary/')
    assert summary.status_code == 200
    assert summary.data['count'] == 2  # default 10%: Ann 30%, Ben 10%
    assert summary.data['top'][0]['name'].startswith('Ann')
    from reports.principal_today import _chronic_absence
    from tests.report_tools.conftest import TODAY
    assert _chronic_absence(org, TODAY)['count'] == 2
