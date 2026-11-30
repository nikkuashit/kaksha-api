"""The full OpenAPI schema (every app) must generate for a super_admin."""


def test_full_openapi_schema_generates(org_a, make_client):
    client = make_client(org_a, 'super_admin')
    response = client.get('/swagger/?format=openapi')
    assert response.status_code == 200, response.content[:500]
    assert b'"paths"' in response.content


def test_docs_are_not_public_outside_debug(org_a, anon_client, settings):
    settings.DEBUG = False
    assert anon_client.get('/swagger/?format=openapi').status_code in (401, 403)
