from django.apps import AppConfig


class WelfareConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'welfare'
    verbose_name = 'Admission categories and scholarships'

    def ready(self):
        from tenants.audit import register
        register('welfare.StudentCategory', org_path=None)
        register('welfare.StudentScholarship')
        register('welfare.Scholarship')
