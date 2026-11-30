from django.db import migrations


def clear_flags(apps, schema_editor):
    """is_staff/is_superuser are not roles: only super_admin keeps them."""
    User = apps.get_model('auth', 'User')
    UserProfile = apps.get_model('accounts', 'UserProfile')
    user_ids = (
        UserProfile.objects.exclude(role='super_admin').values_list('user_id', flat=True)
    )
    User.objects.filter(pk__in=list(user_ids)).filter(
        is_staff=True
    ).update(is_staff=False)
    User.objects.filter(pk__in=list(user_ids)).filter(
        is_superuser=True
    ).update(is_superuser=False)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0005_userprofile_is_demo'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(clear_flags, migrations.RunPython.noop),
    ]
