"""/health/ tells the deploy workflow which commit is live."""
from pathlib import Path


def test_health_is_public_and_reports_ok(anon_client):
    r = anon_client.get('/health/')
    assert r.status_code == 200
    assert r.json()['status'] == 'ok'


def test_health_reports_the_deployed_commit(anon_client, settings, tmp_path):
    (Path(tmp_path) / 'DEPLOYED_COMMIT').write_text('abc123def456\n')
    settings.BASE_DIR = tmp_path
    assert anon_client.get('/health/').json()['commit'] == 'abc123def456'


def test_health_commit_is_null_when_unknown(anon_client, settings, tmp_path):
    settings.BASE_DIR = tmp_path
    assert anon_client.get('/health/').json()['commit'] is None


def test_health_works_even_with_a_stale_token(anon_client):
    anon_client.credentials(HTTP_AUTHORIZATION='Bearer not-a-real-token')
    assert anon_client.get('/health/').status_code == 200


def test_health_is_get_only(anon_client):
    assert anon_client.post('/health/').status_code == 405
