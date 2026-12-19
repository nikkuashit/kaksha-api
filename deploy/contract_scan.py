"""Compare every API call in kaksha-web and kaksha-mobile with the routes Django serves (address AND method).

Run from kaksha-api:  python manage.py shell < deploy/contract_scan.py
The console client calls paths relative to its /platform base, so its entries here are expected noise.
"""
import re, glob
from django.urls import resolve, Resolver404
from django.conf import settings
root = str(settings.BASE_DIR.parent)          # the folder holding kaksha-api, kaksha-web and kaksha-mobile
files = [(f, 'web') for f in glob.glob(f'{root}/kaksha-web/src/**/*.ts*', recursive=True) if not re.search(r'\.test\.|routeTree|\.d\.ts', f)]
files += [(f, 'mobile') for f in glob.glob(f'{root}/kaksha-mobile/**/*.ts*', recursive=True) if not re.search(r'node_modules|\.test\.|__tests__|\.d\.ts', f)]
call = re.compile(r'\.(get|post|put|patch|delete)(?:<[^>(]*>)?\(\s*([`\'"])((?:\$\{API_BASE_URL\})?/[^`\'"]*)\2', re.S)
def allowed(view_callback, probe):
    cls = getattr(view_callback, 'cls', None) or getattr(view_callback, 'view_class', None)
    actions = getattr(view_callback, 'actions', None)
    if actions:
        return {m.upper() for m in actions}
    if cls is not None:
        return {m.upper() for m in cls.http_method_names if hasattr(cls, m)} 
    return None
bad = {}
total = 0
for f, side in files:
    s = open(f, errors='ignore').read()
    for m in call.finditer(s):
        method, _, path = m.group(1).upper(), m.group(2), m.group(3)
        path = path.replace('${API_BASE_URL}', '')
        path = re.sub(r'\$\{[^}]*\}', '00000000-0000-0000-0000-000000000000', path).split('?')[0]
        if not path.startswith('/') or path.count('/') < 2: continue
        path = path.rstrip('/') + '/'
        total += 1
        try:
            match = resolve(path)
        except Resolver404:
            bad.setdefault((method, path), []).append((side, 'NO ROUTE', f)); continue
        ok = allowed(match.func, path)
        if ok is not None and method not in ok and not (method == 'GET' and 'HEAD' in ok):
            bad.setdefault((method, path), []).append((side, 'METHOD NOT ALLOWED (allows ' + '/'.join(sorted(ok)) + ')', f))
print('calls checked', total, 'problems', len(bad))
for (method, path), v in sorted(bad.items()):
    side, why, f = v[0]
    print(f'{method:6} {path} -> {why} [{side}] {f.replace(root + "/", "").split("/src/")[-1]}')
