from django.apps import AppConfig


class HousesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'houses'
    verbose_name = 'Houses and sports'

    def ready(self):
        from tenants.audit import register
        register('houses.House')
        register('houses.StudentHouse')
        register('houses.HousePointEntry')
