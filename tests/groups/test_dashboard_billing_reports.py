"""Dashboard numbers vs independent recomputation, billing roll-up, reports."""
import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from academics.models import Attendance, Student
from fees.models import StudentFee
from tests.groups.conftest import seed_school


@pytest.fixture
def chain(g1, g1a, g1b, make_group_user):
    """Three schools in G1 with different numbers."""
    from tenants.models import Organization
    g1c = Organization.objects.create(name='G1 School C', slug='g1c', email='c@example.com', group=g1)
    from tenants.provisioning import create_trial_subscription
    for o in (g1a, g1b, g1c):
        create_trial_subscription(o)
    seed_school(g1a, 4, paid=Decimal('250'), absent=1)
    seed_school(g1b, 2, paid=Decimal('1000'), absent=0)
    seed_school(g1c, 3, paid=Decimal('0'), fee='500.00', absent=3)
    return [g1a, g1b, g1c]


def _recompute(org):
    studs = Student.all_objects.filter(organization=org, status='active', deleted_at__isnull=True)
    fees = StudentFee.objects.filter(student__organization=org)
    billed = sum(f.final_amount for f in fees)
    collected = sum(f.paid_amount for f in fees)
    today = Attendance.objects.filter(student__organization=org, date=date.today())
    marked = today.count()
    present = today.filter(status='present').count()
    return {'students': studs.count(), 'billed': float(billed), 'collected': float(collected),
            'marked': marked, 'present': present}


@pytest.mark.django_db
class TestDashboard:
    def test_numbers_match_independent_recomputation(self, group_client, g1, chain):
        c = group_client(g1, 'owner')
        data = c.get(f'/groups/{g1.id}/dashboard/').json()
        assert data['group'] == {'id': str(g1.id), 'name': 'Chain One'}
        assert data['generated_at']
        by_slug = {s['slug']: s for s in data['schools']}
        tot_students = tot_billed = tot_coll = tot_marked = tot_present = 0
        for org in chain:
            exp = _recompute(org)
            row = by_slug[org.slug]
            assert row['students'] == exp['students']
            assert row['fees_billed'] == exp['billed']
            assert row['fees_collected'] == exp['collected']
            assert row['fees_outstanding'] == exp['billed'] - exp['collected']
            assert row['attendance_percent_today'] == round(exp['present'] / exp['marked'] * 100, 1)
            assert row['collection_percent'] == round(exp['collected'] / exp['billed'] * 100, 1)
            assert row['sections_not_marked'] == 0
            assert row['subscription_status'] == 'trial'
            assert set(row) >= {'staff', 'chronic_absent_students', 'name'}
            tot_students += exp['students']
            tot_billed += exp['billed']
            tot_coll += exp['collected']
            tot_marked += exp['marked']
            tot_present += exp['present']
        t = data['totals']
        assert t['schools'] == 3 and t['students'] == tot_students == 9
        assert t['fees_billed'] == tot_billed and t['fees_collected'] == tot_coll
        assert t['fees_outstanding'] == tot_billed - tot_coll
        assert t['attendance_percent_today'] == round(tot_present / tot_marked * 100, 1)
        assert by_slug['g1b']['fees_outstanding'] == 0.0

    def test_attendance_null_when_not_marked(self, group_client, g1, g1a):
        seed_school(g1a, 2, mark_today=False)
        data = group_client(g1, 'viewer').get(f'/groups/{g1.id}/dashboard/').json()
        row = data['schools'][0]
        assert row['attendance_percent_today'] is None
        assert data['totals']['attendance_percent_today'] is None

    def test_cached_five_minutes(self, group_client, g1, g1a):
        seed_school(g1a, 2)
        c = group_client(g1, 'owner')
        first = c.get(f'/groups/{g1.id}/dashboard/').json()
        Student.all_objects.filter(organization=g1a).delete()
        with CaptureQueriesContext(connection) as ctx:
            again = c.get(f'/groups/{g1.id}/dashboard/').json()
        assert again['generated_at'] == first['generated_at'] and again['totals']['students'] == 2
        assert len(ctx) < 12  # auth + membership + key lookup only

    def test_query_count_flat_as_students_grow(self, group_client, g1, g1a, g1b):
        from django.core.cache import cache
        seed_school(g1a, 2)
        seed_school(g1b, 2)
        c = group_client(g1, 'owner')
        with CaptureQueriesContext(connection) as small:
            c.get(f'/groups/{g1.id}/dashboard/')
        cache.clear()
        # grow school A fivefold in the same year/section
        from academics.models import AcademicYear, Section
        sec = Section.objects.filter(academic_year__organization=g1a).first()
        ay = AcademicYear.all_objects.get(organization=g1a)
        for i in range(20):
            Student.objects.create(
                organization=g1a, admission_number=f'extra-{i}', first_name=f'E{i}', last_name='X',
                date_of_birth='2015-01-01', gender='male', address_line1='x', city='c', state='s',
                postal_code='1', admission_date='2020-04-01', current_section=sec, academic_year=ay, status='active')
        with CaptureQueriesContext(connection) as big:
            data = c.get(f'/groups/{g1.id}/dashboard/').json()
        assert data['totals']['students'] == 24
        assert len(big) == len(small)

    def test_outsider_and_other_group(self, group_client, g1, g2, g2a, chain):
        other = group_client(g2, 'owner')
        assert other.get(f'/groups/{g1.id}/dashboard/').status_code == 404
        mine = other.get(f'/groups/{g2.id}/dashboard/').json()
        assert [s['slug'] for s in mine['schools']] == ['g2a']
        assert mine['totals']['students'] == 0

    def test_dashboard_excludes_ungrouped(self, group_client, g1, chain, solo):
        seed_school(solo, 7)
        data = group_client(g1, 'owner').get(f'/groups/{g1.id}/dashboard/').json()
        assert 'solo' not in [s['slug'] for s in data['schools']]
        assert data['totals']['students'] == 9


@pytest.mark.django_db
class TestMine:
    def test_mine_shape_and_isolation(self, group_client, g1, g2, g1a, g1b, g2a, solo, make_group_user):
        seed_school(g1a, 3)
        c = group_client(g1, 'viewer')
        data = c.get('/groups/mine/').json()
        assert [g['slug'] for g in data['groups']] == ['chain-one']
        g = data['groups'][0]
        assert g['role'] == 'viewer' and g['name'] == 'Chain One' and g['id'] == str(g1.id)
        assert [s['slug'] for s in g['schools']] == ['g1a', 'g1b']
        a = g['schools'][0]
        assert set(a) == {'id', 'slug', 'name', 'short_name', 'location', 'is_active',
                          'subscription_status', 'student_count'}
        assert a['student_count'] == 3 and a['location'] == 'Korba'

    def test_user_in_two_groups(self, make_group_user, g1, g2, g1a, g2a):
        from tenants.models import GroupMembership
        from tests.groups.conftest import client_for
        u = make_group_user(g1, 'owner')
        GroupMembership.objects.create(user=u, group=g2, role='viewer')
        data = client_for(u).get('/groups/mine/').json()
        assert {(g['slug'], g['role']) for g in data['groups']} == {('chain-one', 'owner'), ('chain-two', 'viewer')}

    def test_super_admin_sees_all(self, super_client, g1, g2, solo):
        data = super_client.get('/groups/mine/').json()
        assert {g['slug'] for g in data['groups']} == {'chain-one', 'chain-two'}


@pytest.mark.django_db
class TestBilling:
    def test_rollup(self, group_client, g1, chain, g2a):
        seed_school(g2a, 50)
        data = group_client(g1, 'owner').get(f'/groups/{g1.id}/billing/').json()
        by = {s['slug']: s for s in data['schools']}
        assert by['g1a']['student_count'] == 4 and Decimal(str(by['g1a']['subtotal'])) == Decimal('40.00')
        assert Decimal(str(by['g1a']['gst_amount'])) == Decimal('7.20')
        assert Decimal(str(by['g1a']['calculated_total'])) == Decimal('47.20')
        assert all(Decimal(str(s['amount_payable'])) == 0 for s in data['schools'])
        t = data['total']
        assert t['student_count'] == 9 and Decimal(str(t['subtotal'])) == Decimal('90.00')
        assert Decimal(str(t['calculated_total'])) == sum(Decimal(str(s['calculated_total'])) for s in data['schools'])
        assert Decimal(str(t['amount_payable'])) == 0 and t['billing_enabled'] is False

    def test_other_group_404(self, group_client, g1, g2):
        assert group_client(g2, 'owner').get(f'/groups/{g1.id}/billing/').status_code == 404


def _csv_rows(resp):
    return list(csv.reader(io.StringIO(resp.content.decode('utf-8-sig'))))


@pytest.mark.django_db
class TestReports:
    def test_students_json_paged_and_csv(self, group_client, g1, chain, solo):
        seed_school(solo, 5)
        c = group_client(g1, 'owner')
        j = c.get(f'/groups/{g1.id}/reports/students/?page_size=4').json()
        assert j['count'] == 9 and len(j['results']) == 4 and j['next']
        assert 'School' in j['columns'] and 'Phone' in j['columns']
        r = c.get(f'/groups/{g1.id}/reports/students/?format=csv')
        assert r.status_code == 200 and r['Content-Type'].startswith('text/csv')
        rows = _csv_rows(r)
        assert rows[0][0] == 'School' and len(rows) == 10
        assert {row[0] for row in rows[1:]} == {'G1 School A', 'G1 School B', 'G1 School C'}

    def test_xlsx(self, group_client, g1, chain):
        from openpyxl import load_workbook
        r = group_client(g1, 'owner').get(f'/groups/{g1.id}/reports/fees/?format=xlsx')
        assert r.status_code == 200 and 'spreadsheetml' in r['Content-Type']
        ws = load_workbook(io.BytesIO(r.content)).active
        assert ws.max_row == 10 and ws['A1'].value == 'School'
        assert '.xlsx' in r['Content-Disposition']

    def test_formula_injection_guard(self, group_client, g1, g1a):
        _ay, _sec, studs = seed_school(g1a, 1)
        studs[0].first_name = '=HYPERLINK("x")'
        studs[0].save()
        rows = _csv_rows(group_client(g1, 'owner').get(f'/groups/{g1.id}/reports/students/?format=csv'))
        assert rows[1][2].startswith("'=")

    def test_viewer_rules(self, group_client, g1, chain):
        v = group_client(g1, 'viewer')
        assert v.get(f'/groups/{g1.id}/reports/students/').status_code == 403
        assert v.get(f'/groups/{g1.id}/reports/students/?format=csv').status_code == 403
        f = v.get(f'/groups/{g1.id}/reports/fees/?format=csv')
        assert f.status_code == 200
        header = _csv_rows(f)[0]
        assert 'Phone' not in header and 'Email' not in header
        a = v.get(f'/groups/{g1.id}/reports/attendance/?format=csv')
        assert a.status_code == 200 and len(_csv_rows(a)) == 4

    def test_attendance_rows(self, group_client, g1, chain):
        rows = _csv_rows(group_client(g1, 'owner').get(f'/groups/{g1.id}/reports/attendance/?format=csv'))
        by = {r[0]: r for r in rows[1:]}
        assert by['G1 School A'][2:5] == ['4', '4', '3']
        assert by['G1 School A'][5] == '75.0'

    def test_other_group_and_bad_inputs(self, group_client, g1, g2, chain):
        assert group_client(g2, 'owner').get(f'/groups/{g1.id}/reports/fees/').status_code == 404
        o = group_client(g1, 'owner')
        assert o.get(f'/groups/{g1.id}/reports/nope/').status_code == 404
        assert o.get(f'/groups/{g1.id}/reports/fees/?format=docx').status_code == 400

    def test_fee_report_only_own_group(self, group_client, g1, g1a, g2a):
        seed_school(g1a, 1)
        seed_school(g2a, 6)
        j = group_client(g1, 'owner').get(f'/groups/{g1.id}/reports/fees/').json()
        assert j['count'] == 1

    def test_pdf_watermark(self, group_client, g1, g1a):
        seed_school(g1a, 1)
        r = group_client(g1, 'owner').get(f'/groups/{g1.id}/reports/fees/?format=pdf&watermark=1&watermark_text=CONF')
        assert r.status_code == 200 and r.content[:4] == b'%PDF'

    def test_throttle_scope_registered(self):
        from tenants.views_groups import GroupReportView
        assert GroupReportView.throttle_scope == 'report_export'
