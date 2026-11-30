from academics.models import ClassTeacher, SubjectTeacher
from .acad_people_helpers import *  # noqa

CT = '/academics/class-teachers/'
ST = '/academics/subject-teachers/'


def results(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def teacher(make_client, org):
    return make_client(org, 'school_staff').profile


def ct_body(sec, prof, **kw):
    d = {'section': str(sec.id), 'teacher': str(prof.id), 'academic_year': str(sec.academic_year_id), 'is_primary': True}
    d.update(kw)
    return d


def test_class_teacher_list_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    sa, sb = make_section(org_a), make_section(org_b)
    mine = ClassTeacher.objects.create(section=sa, teacher=teacher(make_client, org_a), academic_year=sa.academic_year)
    theirs = ClassTeacher.objects.create(section=sb, teacher=teacher(make_client, org_b), academic_year=sb.academic_year)
    assert [x['id'] for x in results(c.get(CT))] == [str(mine.id)]
    assert c.get(f'{CT}{theirs.id}/').status_code == 404
    assert c.delete(f'{CT}{theirs.id}/').status_code == 404
    assert c.get(CT + '?search=zzz').status_code == 200   # search used to FieldError


def test_class_teacher_cross_school_refs_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    sb = make_section(org_b)
    r = c.post(CT, ct_body(sb, teacher(make_client, org_b)), format='json')
    assert r.status_code == 400
    sa = make_section(org_a)
    r = c.post(CT, ct_body(sa, teacher(make_client, org_b)), format='json')
    assert r.status_code == 400
    assert c.post(CT, ct_body(sa, teacher(make_client, org_a)), format='json').status_code == 201


def test_second_assistant_allowed(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    t1, t2, t3 = (teacher(make_client, org_a) for _ in range(3))
    assert c.post(CT, ct_body(sec, t1), format='json').status_code == 201
    assert c.post(CT, ct_body(sec, t2, is_primary=False), format='json').status_code == 201
    assert c.post(CT, ct_body(sec, t3, is_primary=False), format='json').status_code == 201
    # second primary is still refused, same teacher twice too
    assert c.post(CT, ct_body(sec, teacher(make_client, org_a)), format='json').status_code == 400
    assert c.post(CT, ct_body(sec, t2, is_primary=False), format='json').status_code == 400
    assert ClassTeacher.objects.filter(section=sec, is_primary=False).count() == 2


def test_patch_class_teacher_without_section(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    ct = ClassTeacher.objects.create(section=sec, teacher=teacher(make_client, org_a), academic_year=sec.academic_year)
    r = c.patch(f'{CT}{ct.id}/', {'notes': 'hello'}, format='json')
    assert r.status_code == 200, r.content
    ct.refresh_from_db()
    assert ct.notes == 'hello'


def test_class_teacher_write_roles(org_a, make_client):
    sec = make_section(org_a)
    prof = teacher(make_client, org_a)
    for role in ('student', 'parent', 'school_staff'):
        c = make_client(org_a, role)
        assert c.post(CT, ct_body(sec, prof), format='json').status_code == 403
    assert make_client(org_a, 'student').get(CT).status_code == 200


def test_subject_teacher_scoped_and_validated(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    sa, sb = make_section(org_a), make_section(org_b)
    sub_a, sub_b = make_subject(org_a), make_subject(org_b)
    mine = SubjectTeacher.objects.create(section=sa, subject=sub_a, teacher=teacher(make_client, org_a),
                                         academic_year=sa.academic_year)
    SubjectTeacher.objects.create(section=sb, subject=sub_b, teacher=teacher(make_client, org_b),
                                  academic_year=sb.academic_year)
    assert [x['id'] for x in results(c.get(ST))] == [str(mine.id)]
    assert c.get(ST + '?search=zzz').status_code == 200
    body = {'section': str(sb.id), 'subject': str(sub_b.id), 'teacher': str(teacher(make_client, org_b).id),
            'academic_year': str(sb.academic_year_id)}
    assert c.post(ST, body, format='json').status_code == 400
    sa2 = make_section(org_a)
    ok = {'section': str(sa2.id), 'subject': str(sub_a.id), 'teacher': str(teacher(make_client, org_a).id),
          'academic_year': str(sa2.academic_year_id)}
    assert c.post(ST, ok, format='json').status_code == 201
    assert c.patch(f'{ST}{mine.id}/', {'periods_per_week': 4}, format='json').status_code == 200


def test_subject_teacher_write_roles(org_a, make_client):
    sec = make_section(org_a)
    sub = make_subject(org_a)
    prof = teacher(make_client, org_a)
    st = SubjectTeacher.objects.create(section=sec, subject=sub, teacher=prof, academic_year=sec.academic_year)
    body = {'section': str(sec.id), 'subject': str(sub.id), 'teacher': str(prof.id), 'academic_year': str(sec.academic_year_id)}
    for role in ('student', 'parent', 'school_staff'):
        c = make_client(org_a, role)
        assert c.post(ST, body, format='json').status_code == 403
        assert c.post(f'{ST}{st.id}/toggle-active/').status_code == 403
        assert c.delete(f'{ST}{st.id}/').status_code == 403
