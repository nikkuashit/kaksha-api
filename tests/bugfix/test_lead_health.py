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


def test_health_reports_database_ok_and_no_backup_block_without_marker(anon_client, settings, tmp_path):
    settings.BASE_DIR = tmp_path
    body = anon_client.get('/health/').json()
    assert body['database'] == 'ok'
    assert 'backup' not in body


def test_health_reports_backup_age_from_marker(anon_client, settings, tmp_path, monkeypatch):
    import os, time
    marker = Path(tmp_path) / 'LAST_BACKUP_OK'
    marker.write_text('x')
    os.utime(marker, (time.time() - 7200, time.time() - 7200))
    monkeypatch.setenv('BACKUP_MARKER', str(marker))
    body = anon_client.get('/health/').json()
    assert body['backup']['status'] == 'ok'
    assert 1.9 <= body['backup']['age_hours'] <= 2.2
    assert str(tmp_path) not in str(body)


def test_health_flags_stale_backup(anon_client, tmp_path, monkeypatch):
    import os, time
    marker = Path(tmp_path) / 'LAST_BACKUP_OK'
    marker.write_text('x')
    old = time.time() - 80 * 3600
    os.utime(marker, (old, old))
    monkeypatch.setenv('BACKUP_MARKER', str(marker))
    assert anon_client.get('/health/').json()['backup']['status'] == 'stale'


def test_health_503_when_database_unreachable(anon_client, monkeypatch):
    from django.db.backends.utils import CursorWrapper

    real = CursorWrapper.execute

    def boom(self, sql, *a, **k):
        if sql == 'SELECT 1':
            raise RuntimeError('db password=secret at /srv/x')
        return real(self, sql, *a, **k)
    monkeypatch.setattr(CursorWrapper, 'execute', boom)
    r = anon_client.get('/health/')
    assert r.status_code == 503
    assert r.json()['database'] == 'error'
    assert 'secret' not in r.content.decode()
