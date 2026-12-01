"""
deploy/trigger_cpanel_deploy.sh against a fake `curl`, so every path is tested
without a cPanel server: what it asks cPanel, how it reacts to failures, and
that success is decided by the LIVE site reporting the new commit.
"""
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'deploy' / 'trigger_cpanel_deploy.sh'
COMMIT = 'a' * 40
TOKEN = 'SUPER-SECRET-TOKEN-123'

SHIM = r'''#!/usr/bin/env bash
# fake curl: logs the call, answers from files in $MOCK_DIR
url=""; auth=""; data=()
while [ $# -gt 0 ]; do
  case "$1" in
    -H) auth="$2"; shift 2;;
    --data-urlencode) data+=("$2"); shift 2;;
    https://*) url="$1"; shift;;
    *) shift;;
  esac
done
echo "$url | $auth | ${data[*]}" >> "$MOCK_DIR/calls.log"
case "$url" in
  *VersionControl/update*) cat "$MOCK_DIR/update.json";;
  *VersionControlDeployment/create*) cat "$MOCK_DIR/create.json";;
  *health*|*version.json*)
    n=$(cat "$MOCK_DIR/health.n" 2>/dev/null || echo 0); echo $((n+1)) > "$MOCK_DIR/health.n"
    f=$(sed -n "$((n+1))p" "$MOCK_DIR/health.seq"); [ -z "$f" ] && f=$(tail -n1 "$MOCK_DIR/health.seq")
    echo "$f";;
  *) echo "unexpected url $url" >&2; exit 9;;
esac
'''

OK = json.dumps({'status': 1, 'errors': None, 'data': {}})
FAIL = json.dumps({'status': 0, 'errors': ['Repository is not clean'], 'data': None})


def health(commit):
    return json.dumps({'status': 'ok', 'commit': commit})


@pytest.fixture
def run(tmp_path):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    shim = bindir / 'curl'
    shim.write_text(SHIM)
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    mock = tmp_path / 'mock'
    mock.mkdir()

    def _run(update=OK, create=OK, health_seq=None, wait='2', poll='1', env_overrides=None, drop=()):
        (mock / 'update.json').write_text(update)
        (mock / 'create.json').write_text(create)
        (mock / 'health.seq').write_text('\n'.join(health_seq or [health(COMMIT)]) + '\n')
        for f in ('calls.log', 'health.n'):
            (mock / f).unlink(missing_ok=True)
        env = {
            'PATH': f'{bindir}:{os.environ["PATH"]}', 'MOCK_DIR': str(mock),
            'CPANEL_HOST': 'srv.example.com', 'CPANEL_USER': 'acct', 'CPANEL_API_TOKEN': TOKEN,
            'REPO_ROOT': '/home/acct/repositories/kaksha-api', 'BRANCH': 'main',
            'EXPECTED_COMMIT': COMMIT, 'HEALTH_URL': 'https://api.example.com/health/',
            'WAIT_SECONDS': wait, 'POLL_SECONDS': poll,
        }
        env.update(env_overrides or {})
        for k in drop:
            env.pop(k, None)
        proc = subprocess.run(['bash', str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
        calls = (mock / 'calls.log').read_text().splitlines() if (mock / 'calls.log').exists() else []
        return proc, calls

    return _run


def test_success_when_live_site_reports_the_new_commit(run):
    proc, calls = run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert 'Deploy confirmed' in proc.stdout
    assert 'VersionControl/update' in calls[0] and 'VersionControlDeployment/create' in calls[1]


def test_asks_cpanel_for_the_right_repo_branch_and_authenticates_with_the_token(run):
    _, calls = run()
    update = calls[0]
    assert 'https://srv.example.com:2083/execute/VersionControl/update' in update
    assert f'cpanel acct:{TOKEN}' in update
    assert 'repository_root=/home/acct/repositories/kaksha-api' in update and 'branch=main' in update
    assert 'repository_root=/home/acct/repositories/kaksha-api' in calls[1]


def test_token_is_never_printed(run):
    proc, _ = run(update=FAIL)
    assert TOKEN not in proc.stdout + proc.stderr


def test_waits_through_the_old_version_until_the_new_one_is_live(run):
    proc, _ = run(health_seq=[health('b' * 40), health(None), health(COMMIT)], wait='20')
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_update_refused_by_cpanel_fails_and_does_not_deploy(run):
    proc, calls = run(update=FAIL)
    assert proc.returncode == 1
    assert 'Repository is not clean' in proc.stdout
    assert not any('VersionControlDeployment' in c for c in calls)


def test_deployment_refused_by_cpanel_fails(run):
    proc, _ = run(create=FAIL)
    assert proc.returncode == 1 and 'cPanel reported failure' in proc.stdout


def test_cpanel_ok_but_site_never_updates_is_a_failure_not_a_pass(run):
    proc, _ = run(health_seq=[health('b' * 40)], wait='2', poll='1')
    assert proc.returncode == 1
    assert 'not live' in proc.stderr and 'expected' in proc.stderr


def test_html_instead_of_json_is_a_failure(run):
    proc, _ = run(update='<html>Login required</html>')
    assert proc.returncode == 1 and 'not JSON' in proc.stdout


def test_old_style_wrapped_uapi_response_is_understood(run):
    wrapped = json.dumps({'result': {'status': 1, 'errors': None}})
    proc, _ = run(update=wrapped, create=wrapped)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize('missing', ['CPANEL_HOST', 'CPANEL_USER', 'CPANEL_API_TOKEN', 'REPO_ROOT', 'EXPECTED_COMMIT', 'HEALTH_URL'])
def test_missing_configuration_fails_fast_with_its_name(run, missing):
    proc, calls = run(drop=(missing,))
    assert proc.returncode != 0
    assert missing in proc.stderr
    assert calls == []


def test_live_check_uses_a_cache_buster(run):
    _, calls = run()
    health_calls = [c for c in calls if 'api.example.com/health/' in c]
    assert health_calls and '/health/?_=' in health_calls[0]
