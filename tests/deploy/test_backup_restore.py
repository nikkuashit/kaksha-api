"""deploy/backup.sh and deploy/restore.sh against temp dirs (no server needed)."""
import gzip
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / 'deploy'
BACKUP, RESTORE = DEPLOY / 'backup.sh', DEPLOY / 'restore.sh'


@pytest.fixture
def env(tmp_path):
    app = tmp_path / 'app'
    (app / 'media' / 'photos').mkdir(parents=True)
    (app / 'media' / 'photos' / 'a.jpg').write_bytes(b'JPEGDATA')
    db = app / 'db.sqlite3'
    c = sqlite3.connect(db)
    c.execute('create table kids(id integer primary key, name text)')
    c.executemany('insert into kids(name) values (?)', [('Asha',), ('Ravi',)])
    c.commit(); c.close()
    e = dict(os.environ, APP_ROOT=str(app), DB_PATH=str(db), MEDIA_DIR=str(app / 'media'),
             BACKUP_DIR=str(tmp_path / 'bk'), PYTHON=sys.executable)
    for k in ('OFFSITE_HOOK', 'FORCE_WEEKLY', 'KEEP_DAILY', 'KEEP_WEEKLY'):
        e.pop(k, None)
    e['app'] = str(app)
    return e


def sh(script, args=(), env=None, inp=None):
    env = {k: v for k, v in env.items() if k != 'app'}
    return subprocess.run(['bash', str(script), *args], env=env, input=inp,
                          capture_output=True, text=True, timeout=120)


def names(d):
    return sorted(p.name for p in Path(d).glob('*'))


def rows(db):
    c = sqlite3.connect(db)
    try:
        return [r[0] for r in c.execute('select name from kids order by id')]
    finally:
        c.close()


def test_backup_makes_valid_private_copies(env):
    r = sh(BACKUP, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    daily = Path(env['BACKUP_DIR']) / 'daily'
    dbs = list(daily.glob('db-*.sqlite3.gz'))
    media = list(daily.glob('media-*.tar.gz'))
    assert len(dbs) == 1 and len(media) == 1
    for f in dbs + media:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    out = Path(env['BACKUP_DIR']) / 'x.sqlite3'
    out.write_bytes(gzip.decompress(dbs[0].read_bytes()))
    assert rows(out) == ['Asha', 'Ravi']
    assert (Path(env['BACKUP_DIR']) / 'LAST_BACKUP_OK').exists()
    assert 'backup finished ok' in (Path(env['BACKUP_DIR']) / 'backup.log').read_text()
    assert not list(Path(env['BACKUP_DIR']).glob('.tmp.*'))
    assert not (Path(env['BACKUP_DIR']) / '.lock').exists()


def test_backup_fails_nonzero_when_db_missing_and_leaves_no_marker(env):
    Path(env['DB_PATH']).unlink()
    r = sh(BACKUP, env=env)
    assert r.returncode != 0
    assert not (Path(env['BACKUP_DIR']) / 'LAST_BACKUP_OK').exists()


def test_backup_fails_nonzero_on_corrupt_db(env):
    Path(env['DB_PATH']).write_bytes(b'this is not a database' * 100)
    r = sh(BACKUP, env=env)
    assert r.returncode != 0
    assert not list((Path(env['BACKUP_DIR']) / 'daily').glob('db-*'))
    assert not (Path(env['BACKUP_DIR']) / 'LAST_BACKUP_OK').exists()


def test_retention_prunes_daily_and_weekly(env):
    bk = Path(env['BACKUP_DIR'])
    for sub in ('daily', 'weekly'):
        (bk / sub).mkdir(parents=True)
        for d in range(1, 21):
            (bk / sub / f'db-202601{d:02d}-020000.sqlite3.gz').write_text('x')
            (bk / sub / f'media-202601{d:02d}-020000.tar.gz').write_text('x')
    env.update(KEEP_DAILY='3', KEEP_WEEKLY='2', FORCE_WEEKLY='1')
    assert sh(BACKUP, env=env).returncode == 0
    daily = names(bk / 'daily')
    assert len([n for n in daily if n.startswith('db-')]) == 3
    assert len([n for n in daily if n.startswith('media-')]) == 3
    assert 'db-20260101-020000.sqlite3.gz' not in daily
    weekly = names(bk / 'weekly')
    assert len([n for n in weekly if n.startswith('db-')]) == 2
    assert len([n for n in weekly if n.startswith('media-')]) == 2
    # the fresh backups (newest names) survive
    assert any(n > 'db-2026' and n.startswith('db-2') and not n.startswith('db-202601') for n in daily)


def test_offsite_hook_runs_and_its_failure_is_exit_3(env, tmp_path):
    hook = tmp_path / 'hook.sh'
    hook.write_text('#!/bin/bash\necho "$1" > "%s"\n' % (tmp_path / 'hook.out'))
    hook.chmod(0o755)
    env['OFFSITE_HOOK'] = str(hook)
    assert sh(BACKUP, env=env).returncode == 0
    assert (tmp_path / 'hook.out').read_text().strip() == env['BACKUP_DIR']
    bad = tmp_path / 'bad.sh'
    bad.write_text('#!/bin/bash\nexit 7\n'); bad.chmod(0o755)
    env['OFFSITE_HOOK'] = str(bad)
    assert sh(BACKUP, env=env).returncode == 3


def test_second_run_while_locked_is_refused(env):
    lock = Path(env['BACKUP_DIR']) / '.lock'
    lock.mkdir(parents=True)
    assert sh(BACKUP, env=env).returncode == 2


def latest(env, prefix):
    return sorted((Path(env['BACKUP_DIR']) / 'daily').glob(prefix + '-*'))[-1]


def test_restore_verify_changes_nothing(env):
    sh(BACKUP, env=env)
    c = sqlite3.connect(env['DB_PATH']); c.execute("insert into kids(name) values ('New')"); c.commit(); c.close()
    r = sh(RESTORE, [str(latest(env, 'db'))], env=env)
    assert r.returncode == 0 and 'VERIFY OK' in r.stdout, r.stdout + r.stderr
    assert rows(env['DB_PATH']) == ['Asha', 'Ravi', 'New']


def test_restore_round_trip_with_pre_restore_copy(env):
    sh(BACKUP, env=env)
    c = sqlite3.connect(env['DB_PATH']); c.execute("insert into kids(name) values ('Lost')"); c.commit(); c.close()
    r = sh(RESTORE, ['--restore', '--yes', str(latest(env, 'db'))], env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert rows(env['DB_PATH']) == ['Asha', 'Ravi']
    pre = list((Path(env['BACKUP_DIR']) / 'pre-restore').glob('db-before-restore-*'))
    assert len(pre) == 1 and rows(pre[0]) == ['Asha', 'Ravi', 'Lost']
    assert stat.S_IMODE(Path(env['DB_PATH']).stat().st_mode) == 0o600
    assert (Path(env['app']) / 'tmp' / 'restart.txt').exists()


def test_restore_requires_typed_confirmation(env):
    sh(BACKUP, env=env)
    c = sqlite3.connect(env['DB_PATH']); c.execute("insert into kids(name) values ('Keep')"); c.commit(); c.close()
    f = str(latest(env, 'db'))
    r = sh(RESTORE, ['--restore', f], env=env, inp='no\n')
    assert r.returncode != 0 and 'Cancelled' in r.stdout
    assert rows(env['DB_PATH']) == ['Asha', 'Ravi', 'Keep']
    r = sh(RESTORE, ['--restore', f], env=env, inp='RESTORE\n')
    assert r.returncode == 0
    assert rows(env['DB_PATH']) == ['Asha', 'Ravi']


def test_restore_refuses_corrupt_backup_and_keeps_live_db(env, tmp_path):
    bad = tmp_path / 'db-20260101-020000.sqlite3.gz'
    bad.write_bytes(gzip.compress(b'garbage' * 500))
    r = sh(RESTORE, ['--restore', '--yes', str(bad)], env=env)
    assert r.returncode != 0
    assert rows(env['DB_PATH']) == ['Asha', 'Ravi']
    notgz = tmp_path / 'db-x.sqlite3.gz'; notgz.write_text('plain')
    assert sh(RESTORE, ['--restore', '--yes', str(notgz)], env=env).returncode != 0
    assert sh(RESTORE, [str(tmp_path / 'missing.gz')], env=env).returncode != 0


def test_media_restore_round_trip(env):
    sh(BACKUP, env=env)
    photo = Path(env['MEDIA_DIR']) / 'photos' / 'a.jpg'
    photo.write_bytes(b'CHANGED'); (Path(env['MEDIA_DIR']) / 'extra.txt').write_text('e')
    r = sh(RESTORE, ['--restore', '--yes', str(latest(env, 'media'))], env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert photo.read_bytes() == b'JPEGDATA'
    assert not (Path(env['MEDIA_DIR']) / 'extra.txt').exists()
    assert list((Path(env['BACKUP_DIR']) / 'pre-restore').glob('media-before-restore-*'))
