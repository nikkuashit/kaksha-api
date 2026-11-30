from django.urls import include, path


def test_academics_openapi_schema_generates(org_a, make_client):
    """StudentEnrollmentSerializer used to name fields that were not on the model (ImproperlyConfigured)."""
    from drf_yasg import openapi
    from drf_yasg.generators import OpenAPISchemaGenerator
    import academics.urls

    info = openapi.Info(title='t', default_version='v1')
    generator = OpenAPISchemaGenerator(info=info, patterns=[path('academics/', include(academics.urls))])
    admin = make_client(org_a, 'super_admin')
    from rest_framework.test import APIRequestFactory
    from rest_framework.request import Request
    req = Request(APIRequestFactory().get('/swagger/'))
    req.user = admin.user
    schema = generator.get_schema(request=req, public=True)
    assert any('student-enrollments' in p for p in schema['paths']), list(schema['paths'])[:5]
