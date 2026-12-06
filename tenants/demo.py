"""
Self-provisioning demo environment for the public "Try Interactive Demo"
flow (signup wizard + the /demo?role=... sales links). Deliberately a SEPARATE
organization from any real school's data: an isolated, obviously-fake sandbox
("Demo Academy") rather than a real school's records.

Idempotent: safe to call on every demo-login request. The school is created
and seeded once (tenants.demo_seed); later calls only fetch what exists.
Every demo login is a read-only account (BlockDemoWritesMiddleware).
"""
from django.contrib.auth.models import User
from django.db import transaction

DEMO_ORG_SLUG = 'demo-academy'
DEMO_USERNAME = 'demo_viewer'   # the principal login (kept for backwards compatibility)

DEFAULT_ROLE = 'principal'
DEMO_ROLES = ('principal', 'teacher', 'parent', 'student')
ROLE_USERNAMES = {
    'principal': DEMO_USERNAME,
    'teacher': 'demo_teacher',
    'parent': 'demo_parent',
    'student': 'demo_student',
}
ROLE_PROFILE_ROLE = {
    'principal': 'school_admin',
    'teacher': 'school_staff',
    'parent': 'parent',
    'student': 'student',
}
ROLE_NAMES = {
    'principal': ('Sunita', 'Rao'),
    'teacher': ('Meera', 'Iyer'),
    'parent': ('Rohit', 'Mehta'),
    'student': ('Ishaan', 'Verma'),
}
DEMO_MESSAGE = 'This is a demo school. Nothing is sent or charged in demo mode.'
DEMO_PAYMENT_MESSAGE = (
    'Online payments are disabled in the demo school: no real payment is taken. '
    'Create your own school to try payments.'
)


# ---------------------------------------------------------------------------
# demo-mode detection (used by the notification / payment guards)
# ---------------------------------------------------------------------------
def is_demo_organization(organization):
    """True for the demo Organization (instance or pk). Never true for real schools."""
    if organization is None:
        return False
    from tenants.models import Organization
    pk = getattr(organization, 'pk', organization)
    slug = getattr(organization, 'slug', None)
    if slug is not None:
        return slug == DEMO_ORG_SLUG
    return Organization.objects.filter(pk=pk, slug=DEMO_ORG_SLUG).exists()


def in_demo_context(organization=None):
    """
    True when the given organization - or, if none is given, the organization of
    the current request (tenant context) - is the demo school.
    """
    if organization is not None:
        return is_demo_organization(organization)
    from tenants.context import get_current_organization_id
    return is_demo_organization(get_current_organization_id())


# ---------------------------------------------------------------------------
# provisioning
# ---------------------------------------------------------------------------
def get_or_create_demo_environment(role=DEFAULT_ROLE):
    """Returns (organization, user) for the demo sandbox as `role`, creating and
    seeding everything the first time this is called."""
    if role not in DEMO_ROLES:
        raise ValueError(f'Unknown demo role: {role!r}')
    organization = _get_or_create_demo_org()
    ensure_demo_seeded(organization)
    return organization, User.objects.get(username=ROLE_USERNAMES[role])


def _get_or_create_demo_org():
    from tenants.models import Organization, School
    from tenants.provisioning import create_trial_subscription

    organization, created = Organization.objects.get_or_create(
        slug=DEMO_ORG_SLUG,
        defaults={'name': 'Demo Academy', 'email': 'demo@example.com'},
    )
    if created or not School.objects.filter(organization=organization).exists():
        School.objects.create(
            organization=organization,
            name='Demo Academy',
            email='demo@example.com',
            phone='+91-00000-00000',
            address_line1='123 Sample Street',
            city='Pune',
            state='Maharashtra',
            postal_code='000000',
        )
    if not hasattr(organization, 'subscription'):
        create_trial_subscription(organization)
    return organization


def _ensure_role_user(organization, role):
    from accounts.models import UserProfile
    first, last = ROLE_NAMES[role]
    username = ROLE_USERNAMES[role]
    user, created = User.objects.get_or_create(
        username=username,
        defaults={'email': f'{username}@example.com', 'first_name': first, 'last_name': last},
    )
    if created:
        user.set_unusable_password()
        user.save()
    profile = UserProfile.objects.filter(user=user).first()
    if profile is None:
        profile = UserProfile(user=user, role=ROLE_PROFILE_ROLE[role], organization=organization, is_demo=True)
        profile._skip_student_signal = True   # the seed links the real Student/Parent rows
        profile._skip_parent_signal = True
        profile.save()
    elif not profile.is_demo or profile.organization_id != organization.id:
        profile.is_demo, profile.organization = True, organization
        profile.save(update_fields=['is_demo', 'organization'])
    return user


def _is_seeded(organization):
    from academics.models import Student
    from hr.models import EmployeeProfile
    from tenants.demo_seed import STUDENT_TARGET
    return (Student.all_objects.filter(organization=organization).count() >= STUDENT_TARGET
            and EmployeeProfile.all_objects.filter(organization=organization).exists())


def ensure_demo_seeded(organization):
    """Make sure the demo school has its role users and full seed data. A
    school that was only partly seeded (e.g. the old 5-student demo) is wiped
    and reseeded. Safe to call concurrently-ish: one atomic block."""
    from tenants.models import Organization
    from tenants.demo_seed import seed_demo_school, wipe_demo_data

    users = {role: _ensure_role_user(organization, role) for role in DEMO_ROLES}
    if _is_seeded(organization):
        return organization
    with transaction.atomic():
        # Serialise first-time seeding (no-op on SQLite, row lock elsewhere).
        Organization.objects.select_for_update().get(pk=organization.pk)
        if _is_seeded(organization):
            return organization
        wipe_demo_data(organization, keep_usernames=list(ROLE_USERNAMES.values()))
        seed_demo_school(
            organization, users['principal'],
            {'teacher': users['teacher'], 'parent': users['parent'], 'student': users['student']},
        )
    return organization


def reset_demo_environment():
    """Wipe and reseed the demo organization (and only it). Returns seed counts."""
    from tenants.demo_seed import seed_demo_school, wipe_demo_data

    organization = _get_or_create_demo_org()
    users = {role: _ensure_role_user(organization, role) for role in DEMO_ROLES}
    with transaction.atomic():
        wipe_demo_data(organization, keep_usernames=list(ROLE_USERNAMES.values()))
        counts = seed_demo_school(
            organization, users['principal'],
            {'teacher': users['teacher'], 'parent': users['parent'], 'student': users['student']},
        )
    return organization, counts
