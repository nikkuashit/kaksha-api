"""Reading and writing PlatformSetting rows."""
from .models import PlatformSetting

SIGNUP_VERIFICATION = 'signup_verification'


def get(key):
    row = PlatformSetting.objects.filter(key=key).first()
    return row.value if row is not None else None


def put(key, value, user=''):
    row, _ = PlatformSetting.objects.update_or_create(key=key, defaults={'value': value, 'updated_by': user})
    return row
