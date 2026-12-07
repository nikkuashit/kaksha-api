"""
Duplicate-student detection (PRD FR152). Compares within one school only.

Confidence:
    exact     same admission number (case-insensitive)
    high      same date of birth and same normalised first+last name
    possible  same date of birth and a similar name (SequenceMatcher >= 0.85), or
              same parent phone/email and a similar first name

Only same-DOB / same-parent candidates are fetched, so it stays cheap; the work
is batched (`find_candidates_many`) so the Excel import needs 3 queries in total,
not one per row. Inactive students are included (flagged); soft-deleted ones are
excluded when the model has `deleted_at`.
"""
import re
from difflib import SequenceMatcher

from rest_framework import status
from rest_framework.response import Response

from .models import Student, StudentParent

SIMILARITY = 0.85
MAX_CANDIDATES = 10
_TITLES = {'mr', 'mrs', 'ms', 'miss', 'master', 'dr', 'shri', 'shree', 'smt', 'sri', 'kumari', 'kum', 'late'}
_RANK = {'exact': 0, 'high': 1, 'possible': 2}


def normalize_name(text):
    """Lower-case, drop dots/punctuation and honorifics, collapse spaces."""
    words = re.sub(r'[^\w\s]', ' ', (text or '').casefold().replace('.', '')).split()
    return ' '.join(w for w in words if w not in _TITLES)


def _similar(a, b):
    return bool(a) and bool(b) and SequenceMatcher(None, a, b).ratio() >= SIMILARITY


def _phone_variants(phone):
    digits = re.sub(r'\D', '', phone or '')
    if len(digits) >= 12 and digits.startswith('91'):
        digits = digits[-10:]
    digits = digits.lstrip('0') if len(digits) == 11 else digits
    if len(digits) != 10:
        return []
    return [digits, '+91' + digits, '91' + digits, '+91 ' + digits, '0' + digits]


def _live(qs):
    try:
        Student._meta.get_field('deleted_at')
    except Exception:
        return qs
    return qs.filter(deleted_at__isnull=True)


def _entry(first_name='', last_name='', date_of_birth=None, parent_phone='', parent_email='',
           admission_number=''):
    return {
        'name': normalize_name(f'{first_name} {last_name}'),
        'first': normalize_name(first_name),
        'dob': date_of_birth,
        'phones': _phone_variants(parent_phone),
        'email': (parent_email or '').strip().lower(),
        'adm': (admission_number or '').strip().lower(),
    }


def _public(s, confidence, reasons):
    klass = ''
    if s.current_section_id:
        klass = f'{s.current_section.grade.name} - {s.current_section.name}'
    return {
        'id': str(s.id),
        'name': f'{s.first_name} {s.last_name}'.strip(),
        'admission_number': s.admission_number,
        'date_of_birth': s.date_of_birth.isoformat(),
        'class_label': klass,
        'status': s.status,
        'active': s.status == 'active',
        'confidence': confidence,
        'reasons': reasons,
    }


def find_candidates_many(organization, entries, exclude_ids=()):
    """entries: list of dicts from _entry(). -> list (same order) of candidate lists."""
    adms = {e['adm'] for e in entries if e['adm']}
    dobs = {e['dob'] for e in entries if e['dob']}
    phones = {p for e in entries for p in e['phones']}
    emails = {e['email'] for e in entries if e['email']}

    base = _live(Student.all_objects.filter(organization=organization)).select_related('current_section__grade')
    if exclude_ids:
        base = base.exclude(pk__in=list(exclude_ids))

    by_adm = {}
    if adms:
        from django.db.models.functions import Lower
        for s in base.annotate(_adm=Lower('admission_number')).filter(_adm__in=adms):
            by_adm[s._adm] = s
    by_dob = {}
    if dobs:
        for s in base.filter(date_of_birth__in=dobs):
            by_dob.setdefault(s.date_of_birth, []).append(s)
    by_phone, by_email = {}, {}
    if phones or emails:
        from django.db.models import Q
        links = StudentParent.objects.filter(
            student__in=base.values('pk'), parent__organization=organization,
        ).filter(Q(parent__phone__in=phones) | Q(parent__email__in=emails)
                 if emails else Q(parent__phone__in=phones)
                 ).select_related('student__current_section__grade', 'parent')
        for link in links:
            digits = _phone_variants(link.parent.phone)
            for p in digits[:1]:
                by_phone.setdefault(p, {})[link.student_id] = link.student
            if link.parent.email:
                by_email.setdefault(link.parent.email.lower(), {})[link.student_id] = link.student

    out = []
    for e in entries:
        found = {}   # student id -> (confidence, reasons, student)

        def add(s, conf, reason):
            cur = found.get(s.id)
            if cur is None:
                found[s.id] = [conf, [reason], s]
            else:
                if _RANK[conf] < _RANK[cur[0]]:
                    cur[0] = conf
                cur[1].append(reason)

        if e['adm'] and e['adm'] in by_adm:
            add(by_adm[e['adm']], 'exact', 'Same admission number')
        if e['dob']:
            for s in by_dob.get(e['dob'], []):
                other = normalize_name(f'{s.first_name} {s.last_name}')
                if e['name'] and other == e['name']:
                    add(s, 'high', 'Same name and date of birth')
                elif _similar(e['name'], other):
                    add(s, 'possible', 'Same date of birth and a similar name')
        parent_students = {}
        for p in e['phones'][:1]:
            for s in by_phone.get(p, {}).values():
                parent_students[s.id] = (s, 'Same parent phone and a similar first name')
        if e['email']:
            for s in by_email.get(e['email'], {}).values():
                parent_students.setdefault(s.id, (s, 'Same parent email and a similar first name'))
        for s, reason in parent_students.values():
            if _similar(e['first'], normalize_name(s.first_name)):
                add(s, 'possible', reason)

        ranked = sorted(found.values(), key=lambda v: (_RANK[v[0]], v[2].first_name))
        out.append([_public(s, conf, reasons) for conf, reasons, s in ranked[:MAX_CANDIDATES]])
    return out


def find_candidates(organization, first_name, last_name, date_of_birth, parent_phone='',
                    parent_email='', admission_number='', exclude_ids=()):
    entry = _entry(first_name, last_name, date_of_birth, parent_phone, parent_email, admission_number)
    return find_candidates_many(organization, [entry], exclude_ids)[0]


def annotate_import_rows(organization, results):
    """
    Add a warning (not an error) to each importable row that looks like an existing
    student. One batched lookup. Returns the number of rows flagged.
    """
    rows = [r for r in results if not r.errors and r.action == 'create' and r.parsed.get('date_of_birth')]
    if not rows:
        return 0
    entries = []
    for r in rows:
        parent = r.parsed.get('parent') or {}
        entries.append(_entry(r.raw.get('first_name', ''), r.raw.get('last_name', ''), r.parsed['date_of_birth'],
                              parent.get('phone', ''), parent.get('email', '')))
        entries[-1]['adm'] = ''   # admission-number clashes are handled by the import itself
    flagged = 0
    for r, candidates in zip(rows, find_candidates_many(organization, entries)):
        if candidates:
            c = candidates[0]
            r.warn('first_name', f'Possible duplicate of {c["name"]} ({c["admission_number"]})')
            flagged += 1
    return flagged


def parent_contact(data):
    """First parent phone/email in validated admission data."""
    parents = data.get('parents') or ([data['parent_info']] if data.get('parent_info') else [])
    phone = next((p.get('phone') for p in parents if p.get('phone')), '')
    email = next((p.get('email') for p in parents if p.get('email')), '')
    return phone, email


def duplicate_conflict(request, organization, data):
    """
    A 409 Response if `data` (validated admission/student data) looks like an existing
    student and the caller has not sent confirm_not_duplicate=true; else None.
    """
    confirm = request.data.get('confirm_not_duplicate')
    if confirm is True or str(confirm).lower() in ('true', '1'):
        return None
    phone, email = parent_contact(data)
    candidates = find_candidates(
        organization, data.get('first_name', ''), data.get('last_name', ''), data.get('date_of_birth'),
        phone, email,
    )
    candidates = [c for c in candidates if c['confidence'] != 'exact']
    if not candidates:
        return None
    return Response({
        'code': 'possible_duplicate',
        'detail': 'A student that looks the same already exists. Review it, or confirm this is a different student.',
        'candidates': candidates,
    }, status=status.HTTP_409_CONFLICT)
