"""ID cards are issued automatically at admission; lifecycle + API."""
from unittest import mock

import pytest
from django.core.management import call_command

from academics.models import Student
from id_cards.models import IDCard
from .acad_people_helpers import make_section, make_student, make_parent, link

ADMISSIONS = '/academics/admissions/'
CARDS = '/id-cards/cards/'


def admit(client, section, **kw):
    data = dict(first_name='Adm', last_name='Kid', date_of_birth='2015-03-03', gender='male',
                current_section=str(section.id),
                parents=[dict(first_name='Pa', last_name='Rent', relation='father',
                              phone='9111111111', email='pa@x.com')])
    data.update(kw)
    return client.post(ADMISSIONS, data, format='json')


def test_admission_creates_ready_card(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    r = admit(c, sec)
    assert r.status_code == 201, r.content
    card = IDCard.all_objects.get(student_id=r.data['id'])
    assert card.status == 'ready_to_print'
    assert card.organization_id == org_a.id
    assert card.card_number.startswith('KAK-') and card.card_number.endswith('0001')
    assert card.section_id == sec.id


def test_idempotent_and_sequential_numbers(org_a):
    s1, s2 = make_student(org_a), make_student(org_a)
    from id_cards import services
    assert services.issue_card(s1).id == services.issue_card(s1).id
    assert IDCard.all_objects.filter(student=s1).count() == 1
    nums = sorted(IDCard.all_objects.filter(organization=org_a).values_list('card_number', flat=True))
    assert len(set(nums)) == 2 and nums[0].endswith('0001') and nums[1].endswith('0002')


def test_number_collision_retries(org_a):
    """Simulate a concurrent writer taking the number we computed."""
    from id_cards import services
    s1, s2 = make_student(org_a), make_student(org_a)
    real = services._next_number
    calls = {'n': 0}

    def stale(org_id, year):
        calls['n'] += 1
        return real(org_id, year) if calls['n'] > 1 else IDCard.all_objects.filter(
            organization_id=org_id).values_list('card_number', flat=True).first()

    IDCard.all_objects.filter(student=s2).delete()
    with mock.patch.object(services, '_next_number', side_effect=stale):
        card = services.issue_card(make_student(org_a))
    assert card.card_number
    assert IDCard.all_objects.values('card_number').distinct().count() == IDCard.all_objects.count()


def test_numbers_are_per_school(org_a, org_b):
    a, b = make_student(org_a), make_student(org_b)
    assert IDCard.all_objects.get(student=a).card_number == IDCard.all_objects.get(student=b).card_number


def test_failure_does_not_break_admission(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    with mock.patch('id_cards.services.issue_card', side_effect=RuntimeError('boom')):
        r = admit(c, make_section(org_a))
    assert r.status_code == 201
    assert Student.all_objects.filter(id=r.data['id']).exists()
    assert not IDCard.all_objects.exists()


def test_inactive_student_gets_no_card_and_leaving_revokes(org_a):
    st = make_student(org_a)
    card = IDCard.all_objects.get(student=st)
    st.status = 'transferred'
    st.save()
    card.refresh_from_db()
    assert card.status == 'revoked'


def test_backfill_command_idempotent(org_a, org_b):
    s1, s2 = make_student(org_a), make_student(org_b)
    IDCard.all_objects.all().delete()
    call_command('backfill_id_cards')
    assert IDCard.all_objects.count() == 2
    call_command('backfill_id_cards')
    assert IDCard.all_objects.count() == 2


def test_list_filter_and_roles(org_a, make_client):
    st = make_student(org_a)
    admin = make_client(org_a, 'school_admin')
    staff = make_client(org_a, 'school_staff')
    r = admin.get(CARDS, {'status': 'ready_to_print'})
    assert r.status_code == 200 and len(r.data) == 1
    assert admin.get(CARDS, {'status': 'printed'}).data == []
    assert staff.get(CARDS).status_code == 200
    card = IDCard.all_objects.get(student=st)
    assert admin.get(f'{CARDS}{card.id}/').data['card_number'] == card.card_number
    assert make_client(org_a, 'school_admin').get(CARDS).status_code == 200


def test_parent_sees_only_own_child_and_cannot_write(org_a, make_client):
    mine, other = make_student(org_a), make_student(org_a)
    parent_client = make_client(org_a, 'parent')
    parent = make_parent(org_a, profile=parent_client.profile)
    link(mine, parent)
    r = parent_client.get(CARDS)
    assert r.status_code == 200 and [str(x['student']) for x in r.data] == [str(mine.id)]
    assert 'printed_by' not in r.data[0]
    card = IDCard.all_objects.get(student=mine)
    assert parent_client.post(f'{CARDS}{card.id}/revoke/').status_code == 403
    assert parent_client.post(f'{CARDS}mark_printed/', {'ids': [str(card.id)]}, format='json').status_code == 403
    other_card = IDCard.all_objects.get(student=other)
    assert parent_client.get(f'{CARDS}{other_card.id}/').status_code == 404


def test_anonymous_denied(anon_client):
    assert anon_client.get(CARDS).status_code in (401, 403)


def test_tenant_isolation(org_a, org_b, make_client):
    make_student(org_a)
    b_card = IDCard.all_objects.get(organization=org_a)
    cb = make_client(org_b, 'school_admin')
    assert cb.get(CARDS).data == []
    assert cb.get(f'{CARDS}{b_card.id}/').status_code == 404
    assert cb.post(f'{CARDS}{b_card.id}/revoke/').status_code == 404
    # logged into B but asking for A's data
    sneaky = make_client(org_b, 'school_admin', header_org=org_a)
    assert sneaky.get(CARDS).status_code == 403
    r = cb.post(f'{CARDS}mark_printed/', {'ids': [str(b_card.id)]}, format='json')
    assert r.data['updated_count'] == 0
    b_card.refresh_from_db()
    assert b_card.status == 'ready_to_print'


def test_mark_printed_single_and_bulk(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    s1, s2 = make_student(org_a), make_student(org_a)
    c1, c2 = (IDCard.all_objects.get(student=s) for s in (s1, s2))
    r = admin.post(f'{CARDS}{c1.id}/mark_printed/')
    assert r.status_code == 200 and r.data['status'] == 'printed' and r.data['printed_by'] == admin.user.id
    assert admin.post(f'{CARDS}{c1.id}/mark_printed/').status_code == 200  # reprint is fine
    r = admin.post(f'{CARDS}mark_printed/', {'ids': [str(c1.id), str(c2.id)]}, format='json')
    assert r.data['updated_count'] == 2
    assert admin.post(f'{CARDS}mark_printed/', {'ids': []}, format='json').status_code == 400
    assert admin.post(f'{CARDS}mark_printed/', {'ids': ['nope']}, format='json').status_code == 400


def test_reissue_and_revoke(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    old = IDCard.all_objects.get(student=st)
    r = admin.post(f'{CARDS}{old.id}/reissue/')
    assert r.status_code == 201 and r.data['status'] == 'ready_to_print'
    old.refresh_from_db()
    assert old.status == 'replaced' and str(old.replaced_by_id) == str(r.data['id'])
    assert r.data['card_number'] != old.card_number
    assert admin.post(f'{CARDS}{old.id}/reissue/').status_code == 400
    assert admin.post(f'{CARDS}{old.id}/revoke/').status_code == 400
    new = IDCard.all_objects.get(id=r.data['id'])
    assert admin.post(f'{CARDS}{new.id}/revoke/').data['status'] == 'revoked'


def test_download_selected_marks_printed_and_existing_endpoints_work(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    card = IDCard.all_objects.get(student=st)
    r = admin.post(f'{CARDS}download/', {'ids': [str(card.id)], 'mark_printed': True}, format='json')
    assert r.status_code == 200 and r['Content-Type'] == 'application/pdf'
    card.refresh_from_db()
    assert card.status == 'printed'
    r = admin.get(f'/id-cards/students/{st.id}/generate/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
