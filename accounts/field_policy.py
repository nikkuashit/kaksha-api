"""
Who may see which FIELDS of a record (one table, like ``platform_ops/capabilities.py`` for the company console).

Endpoint permission classes decide who may call a view; this decides what a permitted caller sees inside the answer.
Each resource lists its fields and the roles that see them in full or masked; any other role gets them REMOVED.
Masking uses the hub's ``mask_contact`` (``********3210`` / ``a***@domain``); a role that may reveal a masked value
does it through an audited, throttled call (``POST /academics/parents/<id>/reveal-contact/``), never in a list.

Change a rule HERE and the role-by-field matrix test (tests/bugfix/test_field_policy_matrix.py) shows the effect, so a
role can never gain a field by accident.

The gate tool ``pickup-summary`` is a deliberate exception: staff at the gate must be able to phone a guardian at once.
"""
from .permissions import (
    ACCOUNTANT, ADMIN_ROLES, CLERK, COUNSELLOR, GROUP_ADMIN, NURSE, PARENT, SCHOOL_STAFF, get_role,
)

FULL, MASKED, HIDDEN = 'full', 'masked', 'hidden'

_ADMIN = tuple(ADMIN_ROLES) + (GROUP_ADMIN,)

POLICY = {
    # A guardian's phone numbers and e-mail.
    'parent.contact': {
        'fields': ('phone', 'alternate_phone', 'email'),
        'full': _ADMIN + (CLERK, ACCOUNTANT, COUNSELLOR, PARENT),
        'masked': (SCHOOL_STAFF, NURSE),
        'reveal': (SCHOOL_STAFF, NURSE),
    },
    # Custody is a legal fact: visible to the office and counsellors, not to every teacher.
    'guardian.custody': {
        'fields': ('has_custody',),
        'full': _ADMIN + (CLERK, COUNSELLOR),
        'masked': (),
        'reveal': (),
    },
}


# Resources whose fields are protected by WHO MAY CALL THE ENDPOINT rather than by masking inside an answer. They are
# listed here so the whole picture is in one place, and tests/bugfix/test_field_policy_matrix.py fails if one of them
# opens up to another role.
ENDPOINT_GATED = {
    # Fee concessions (discounts, scholarships) and the amounts they take off: the school office for finance only.
    'fees.concession': {'/fees/discounts/': (ADMIN_ROLES[0], ACCOUNTANT), '/welfare/scholarships/': (ADMIN_ROLES[0],),
                        '/welfare/awards/': (ADMIN_ROLES[0],)},
    # Statutory profile (social category, religion, disability, BPL, ID last 4): the school administrator only.
    'statutory': {'/compliance/student-profiles/<student>/': (ADMIN_ROLES[0],)},
    # RTE / admission category tag: office staff, and a teacher for the students of their own sections (read only).
    'welfare.category': {'/welfare/student-categories/': (ADMIN_ROLES[0], CLERK, SCHOOL_STAFF)},
}


def access(user, resource):
    """'full', 'masked' or 'hidden' for this user and resource."""
    rule = POLICY[resource]
    role = get_role(user)
    if role in rule['full']:
        return FULL
    if role in rule['masked']:
        return MASKED
    return HIDDEN


def may_reveal(user, resource):
    return get_role(user) in POLICY[resource]['reveal']


def _mask(value):
    from notifications.hub.adapters.base import mask_contact
    return mask_contact(value)


def apply_to_dict(row, user, resource, key_map=None):
    """Apply one resource's rule to a dict in place. ``key_map`` maps policy field names to the dict's keys."""
    mode = access(user, resource)
    if mode == FULL or not isinstance(row, dict):
        return row
    masked_any = False
    for field in POLICY[resource]['fields']:
        key = (key_map or {}).get(field, field)
        if key not in row:
            continue
        if mode == MASKED:
            row[key] = _mask(row[key])
            masked_any = True
        else:
            row.pop(key)
    if masked_any:
        row['contact_masked'] = True
    return row


def apply(data, user, resource, key_map=None):
    """Apply to a dict, a list of dicts, or a paginated ``{'results': [...]}``."""
    if isinstance(data, dict) and isinstance(data.get('results'), list):
        for item in data['results']:
            apply_to_dict(item, user, resource, key_map)
    elif isinstance(data, (list, tuple)):
        for item in data:
            apply_to_dict(item, user, resource, key_map)
    else:
        apply_to_dict(data, user, resource, key_map)
    return data
