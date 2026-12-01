#!/usr/bin/env python3
"""
Read-only sweep of the Kaksha API: calls every GET endpoint listed in the API's
own OpenAPI schema and reports which ones fail.

SAFE FOR PRODUCTION BY DESIGN
  * Only GET requests are sent (plus the one POST that signs in).
  * Endpoints whose names suggest side effects (send, webhook, clear, mark,
    resolve, emergency, generate_receipt, ...) are skipped. Change with --skip.
  * Response bodies are never printed or saved; only "METHOD path -> status".
  * The password is read from the KAKSHA_PASS variable or a hidden prompt and
    is never printed or written anywhere.

USAGE (your own terminal, with Python 3.8+; no packages to install)
    python3 deploy/smoke_sweep.py https://api.kaksha.curiositydesk.com
    KAKSHA_USER=admin python3 deploy/smoke_sweep.py https://api.example.com --report sweep.json

The account must be a super admin: the OpenAPI schema is hidden from everyone
else when the server runs in production.

READING THE RESULT
    5xx   a real server error. These are the ones to fix.
    404   the route is in the schema but the server says it does not exist.
    403   not allowed. Expected for an account that has no school selected.
    400   the endpoint needs query parameters the sweep does not know.
    2xx   works.
"""
import argparse
import collections
import getpass
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_SKIP = (
    r'webhook|logout|send|bulk|clear|resolve|emergency|mark|delete|trigger|sync|'
    r'generate_receipt|check_in|check_out|check-in|check-out|approve|reject|cancel|'
    r'publish|lock|unlock|initiate|verify_payment|create_payment|set_password|'
    r'reset_password|change-password|download'
)


class HttpTransport:
    """Talks to a real server over HTTPS."""

    def __init__(self, base_url, timeout=30):
        self.base = base_url.rstrip('/')
        self.timeout = timeout
        self.calls = []

    def request(self, method, path, headers=None, body=None):
        self.calls.append(method)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header('Accept', 'application/json')
        if data is not None:
            req.add_header('Content-Type', 'application/json')
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode('utf-8', 'replace')
        except Exception as err:  # connection errors, timeouts, TLS problems
            return 0, f'{type(err).__name__}: {err}'


class DjangoTransport:
    """Talks to the app in-process (used by the tests and for local rehearsal)."""

    def __init__(self, host='testserver'):
        from django.test import Client
        # a real server answers a crash with HTTP 500 instead of raising
        self.client = Client(raise_request_exception=False)
        self.host = host
        self.calls = []

    def request(self, method, path, headers=None, body=None):
        self.calls.append(method)
        extra = {'HTTP_HOST': self.host, 'secure': True}
        for key, value in (headers or {}).items():
            extra['HTTP_' + key.upper().replace('-', '_')] = value
        func = getattr(self.client, method.lower())
        if body is not None:
            resp = func(path, data=json.dumps(body), content_type='application/json', **extra)
        else:
            resp = func(path, **extra)
        return resp.status_code, resp.content.decode('utf-8', 'replace')


def _json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def login(transport, username, password):
    status, text = transport.request('POST', '/auth/login/', body={'username': username, 'password': password})
    data = _json(text) or {}
    token = data.get('access') or data.get('access_token') or data.get('token')
    if status != 200 or not token:
        raise SystemExit(f'Sign-in failed (HTTP {status}). Check the username and password.')
    return token


def list_schools(transport, auth):
    status, text = transport.request('GET', '/tenants/organizations/', headers=auth)
    data = _json(text)
    if status != 200 or data is None:
        return []
    rows = data.get('results', data) if isinstance(data, dict) else data
    return [r['slug'] for r in rows if isinstance(r, dict) and r.get('slug')]


def get_operations(transport, auth):
    status, text = transport.request('GET', '/swagger/?format=openapi', headers=auth)
    schema = _json(text)
    if status != 200 or not schema or 'paths' not in schema:
        raise SystemExit(
            f'Could not read the API schema (HTTP {status}). The account must be a super admin, '
            'and the server must be reachable.')
    ops = []
    for path, item in schema['paths'].items():
        get = item.get('get') if isinstance(item, dict) else None
        if not get:
            continue
        params = list(get.get('parameters', [])) + list(item.get('parameters', []))
        required_query = [p['name'] for p in params if p.get('in') == 'query' and p.get('required')]
        ops.append({'path': path, 'required_query': required_query})
    return ops


def _first_id(text):
    data = _json(text)
    rows = data.get('results', data) if isinstance(data, dict) else data
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0].get('id') or rows[0].get('pk')
    return None


def run_sweep(transport, username, password, skip=DEFAULT_SKIP, delay=0.0, max_calls=1000, log=print):
    skip_re = re.compile(skip, re.I) if skip else None
    token = login(transport, username, password)
    auth = {'Authorization': f'Bearer {token}'}
    schools = list_schools(transport, auth)
    ops = get_operations(transport, auth)
    log(f'signed in; {len(ops)} GET endpoints in the schema; schools visible: {len(schools)}')

    contexts = [('no school selected', {})] + [(f'school {s}', {'X-Org-Slug': s}) for s in schools[:2]]
    results = []          # (context, path, status)
    skipped = collections.Counter()
    ids = {}              # list path -> first id seen, per context
    calls = 0

    for label, extra in contexts:
        headers = dict(auth, **extra)
        ids.clear()
        plain = [o for o in ops if '{' not in o['path']]
        detail = [o for o in ops if re.search(r'\{[^}/]+\}/?$', o['path']) and o['path'].count('{') == 1]
        for o in plain + detail:
            path = o['path']
            if skip_re and skip_re.search(path):
                skipped['side-effect name'] += 1
                continue
            if o['required_query']:
                skipped['needs query parameters'] += 1
                continue
            if '{' in path:
                parent = re.sub(r'\{[^}/]+\}/?$', '', path)
                ident = ids.get(parent)
                if not ident:
                    skipped['no example id available'] += 1
                    continue
                path = re.sub(r'\{[^}/]+\}', str(ident), path)
            if calls >= max_calls:
                skipped['call limit reached'] += 1
                continue
            status, text = transport.request('GET', path, headers=headers)
            calls += 1
            results.append((label, o['path'], status))
            if status == 200 and '{' not in o['path']:
                first = _first_id(text)
                if first:
                    ids[o['path']] = first
            if delay:
                time.sleep(delay)
    return {'results': results, 'skipped': dict(skipped), 'schools': len(schools), 'endpoints': len(ops), 'calls': calls}


def summarize(report, log=print):
    by_status = collections.Counter()
    for _, _, status in report['results']:
        by_status['5xx' if status >= 500 else ('connection error' if status == 0 else f'{status // 100}xx')] += 1
    log('')
    log(f"calls made: {report['calls']} (GET only) | skipped: {report['skipped']}")
    log('status mix: ' + ', '.join(f'{k}: {v}' for k, v in sorted(by_status.items())))
    bad = [(c, p, s) for c, p, s in report['results'] if s >= 500 or s == 0]
    notfound = [(c, p, s) for c, p, s in report['results'] if s == 404]
    if bad:
        log('\nSERVER ERRORS / UNREACHABLE (fix these):')
        for c, p, s in bad:
            log(f'  {s or "ERR"}  {p}   [{c}]')
    if notfound:
        log('\n404 (route is in the schema but not served):')
        for c, p, s in notfound[:30]:
            log(f'  404  {p}   [{c}]')
    if not bad:
        log('\nNo server errors.')
    return len(bad)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Read-only sweep of every GET endpoint in the Kaksha API.')
    ap.add_argument('base_url', help='e.g. https://api.kaksha.curiositydesk.com')
    ap.add_argument('--user', default=os.environ.get('KAKSHA_USER'))
    ap.add_argument('--skip', default=DEFAULT_SKIP, help='regex of paths to never call')
    ap.add_argument('--delay', type=float, default=0.2, help='seconds between calls (default 0.2)')
    ap.add_argument('--max-calls', type=int, default=1000)
    ap.add_argument('--report', help='write a JSON report (paths and status codes only)')
    args = ap.parse_args(argv)
    user = args.user or input('Username: ')
    password = os.environ.get('KAKSHA_PASS') or getpass.getpass('Password (hidden): ')
    transport = HttpTransport(args.base_url)
    report = run_sweep(transport, user, password, skip=args.skip, delay=args.delay, max_calls=args.max_calls)
    failures = summarize(report)
    if args.report:
        with open(args.report, 'w') as fh:
            json.dump({'results': [{'context': c, 'path': p, 'status': s} for c, p, s in report['results']],
                       'skipped': report['skipped']}, fh, indent=2)
        print(f'report written to {args.report}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
