"""Field-level permission helpers for student data (medical fields)."""
from accounts.permissions import can_see_medical_fields

MEDICAL_KEYS = ('blood_group',)


def _strip(obj):
    if isinstance(obj, dict):
        for key in MEDICAL_KEYS:
            obj.pop(key, None)
        for value in obj.values():
            _strip(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _strip(item)


def strip_medical_from_response(response, user):
    """Remove medical keys from a DRF response unless `user` may see them."""
    if can_see_medical_fields(user):
        return response
    data = getattr(response, 'data', None)
    if data is not None:
        _strip(data)
    return response
