"""
Who gets an event.

Guardians come ONLY from StudentParent links that are not end-dated, for a student who is not
soft-deleted, in the same school as the event; the guardian record must be active and not
deleted. Sev 5 contacts every emergency contact in call order (falling back to all linked
guardians when none is flagged); sev <= 4 contacts the primary guardian plus guardians with
portal access. In-app/push only reach guardians who still have portal access.
"""
import re
from dataclasses import dataclass
from typing import Optional

from django.contrib.auth.models import User

from ..models_hub import ChannelConsent, GuardianNotificationPreference
from .render import FALLBACK_LANGUAGE

HINDI_BELT = {'chhattisgarh', 'madhya pradesh', 'uttar pradesh', 'bihar', 'rajasthan', 'haryana', 'delhi',
              'jharkhand', 'uttarakhand', 'himachal pradesh'}


@dataclass
class Recipient:
    guardian: object = None            # academics.Parent
    user: Optional[User] = None        # login (guardian's, or the staff member)
    phone: str = ''
    email: str = ''
    has_portal: bool = False
    priority: int = 0
    is_emergency: bool = False
    name: str = ''
    relation: str = ''
    external_ok: bool = True           # False when another guardian already covers this phone

    @property
    def key(self):
        return ('g', self.guardian.pk) if self.guardian is not None else ('u', self.user.pk if self.user else None)


def normalise_phone(phone):
    digits = re.sub(r'\D', '', phone or '')
    return digits[-10:] if len(digits) >= 10 else digits


def _links_query(today=None):
    from academics.models import StudentParent
    from academics.models_safety import relationship_active_q
    return StudentParent.objects.filter(
        relationship_active_q(today=today), parent__deleted_at__isnull=True, parent__is_active=True,
    ).select_related('parent', 'parent__user_profile__user').order_by('priority', '-is_primary', 'created_at')


def _recipients_from_links(links, severity):
    """The Recipients for ONE student's (ordered, active) guardian links."""
    if severity >= 5:
        chosen = [l for l in links if l.is_emergency_contact] or links
    else:
        chosen = [l for l in links if l.is_primary or l.portal_access]
    out, seen_phones = [], set()
    for link in chosen:
        parent = link.parent
        profile = parent.user_profile
        user = profile.user if profile is not None and profile.user.is_active else None
        phone = (parent.phone or parent.alternate_phone or '').strip()
        norm = normalise_phone(phone)
        ok = bool(norm) and norm not in seen_phones
        if norm:
            seen_phones.add(norm)
        out.append(Recipient(
            guardian=parent, user=user if link.portal_access else None, phone=phone, email=parent.email or '',
            has_portal=bool(link.portal_access and user), priority=link.priority,
            is_emergency=link.is_emergency_contact, name=f'{parent.first_name} {parent.last_name}'.strip(),
            relation=parent.relation, external_ok=ok or not norm))
    return out


def resolve_guardians(student, severity, today=None):
    """Recipients for an event about ``student`` (empty when the student is gone)."""
    if student is None or getattr(student, 'deleted_at', None) is not None:
        return []
    links = list(_links_query(today).filter(student=student, parent__organization_id=student.organization_id))
    return _recipients_from_links(links, severity)


def resolve_guardians_bulk(students, severity, today=None):
    """{student_id: [Recipient]} for many students in ONE query (same rules as resolve_guardians)."""
    from django.db.models import F
    students = [s for s in students if getattr(s, 'deleted_at', None) is None]
    by_student = {s.pk: [] for s in students}
    if not students:
        return by_student
    links = _links_query(today).filter(student__in=students, parent__organization_id=F('student__organization_id'))
    for link in links:
        by_student[link.student_id].append(link)
    return {sid: _recipients_from_links(l, severity) for sid, l in by_student.items()}


def staff_for_role(organization, role, student=None):
    """Users who can act on a call task of this role, in this school only."""
    from accounts.models import UserProfile
    base = UserProfile.objects.filter(organization=organization, user__is_active=True)
    if role == 'fee_desk':
        profiles = base.filter(role__in=('accountant', 'school_admin'))
    elif role == 'principal':
        profiles = base.filter(role='school_admin')
    elif role == 'class_teacher':
        if student is None or student.current_section_id is None:
            return []
        from academics.models import ClassTeacher, Section
        ids = list(ClassTeacher.objects.filter(section_id=student.current_section_id)
                   .order_by('-is_primary', 'assigned_at').values_list('teacher_id', flat=True))
        head = Section.objects.filter(pk=student.current_section_id).values_list('class_teacher_id', flat=True).first()
        if head and head not in ids:
            ids.insert(0, head)
        order = {pid: i for i, pid in enumerate(ids)}
        profiles = sorted(base.filter(pk__in=ids).select_related('user'), key=lambda p: order[p.pk])
        return [p.user for p in profiles]
    else:
        return []
    return [p.user for p in profiles.select_related('user').order_by('created_at')]


def get_preference(guardian=None, user=None):
    qs = GuardianNotificationPreference.all_objects
    if guardian is not None:
        pref = qs.filter(guardian=guardian).first()
        if pref:
            return pref
    if user is not None:
        return qs.filter(user=user).first()
    return None


def language_for(cfg, organization, guardian=None, user=None):
    """Guardian's choice, else the school's default, else by state (Hindi belt), else English."""
    return language_from_pref(cfg, organization, get_preference(guardian, user))


def language_from_pref(cfg, organization, pref):
    if pref and pref.language:
        return pref.language
    if cfg is not None and cfg.default_language:
        return cfg.default_language
    state = (getattr(organization, 'state', '') or '').strip().lower()
    return 'hi' if state in HINDI_BELT else FALLBACK_LANGUAGE


def consent_allows(cfg, guardian, channel):
    """in_app/push: yes unless opted out. whatsapp/sms/voice: opted_in yes, opted_out NEVER,
    unknown/no row -> the school's assume_consent flag."""
    if guardian is None:
        return True
    row = ChannelConsent.all_objects.filter(guardian=guardian, channel=channel).first()
    if row is not None and row.status == 'opted_out':
        return False
    if channel in ('in_app', 'push'):
        return True
    if row is not None and row.status == 'opted_in':
        return True
    return bool(cfg is not None and cfg.assume_consent_for_transactional)


def set_consent(guardian, channel, status, source, now):
    row, _ = ChannelConsent.all_objects.get_or_create(
        guardian=guardian, channel=channel, defaults={'organization_id': guardian.organization_id})
    row.status, row.source = status, source[:30]
    if status == 'opted_in':
        row.opted_in_at = now
    elif status == 'opted_out':
        row.opted_out_at = now
    row.save()
    return row
