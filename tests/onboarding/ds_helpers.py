"""Build workbook sheets from dataset definitions (headers come from the registry, rows are dicts)."""
from onboarding import registry, templates

from .helpers import BASE, commit_all, upload  # noqa: F401


def sheet(key, rows):
    """-> {sheet title: (header, [row lists])} for dataset ``key``; ``rows`` are {column name: value}."""
    ds = registry.get(key)
    header = [templates.header_text(c) for c in ds.columns]
    return {ds.sheet_name: (header, [[r.get(c.name, '') for c in ds.columns] for r in rows])}


def sheets(**by_key):
    out = {}
    for key, rows in by_key.items():
        out.update(sheet(key, rows))
    return out


def run(client, key_rows, commit=True, **extra):
    """Upload (validate) then optionally commit; -> (validation response, last commit response or None)."""
    r = upload(client, sheets(**key_rows))
    assert r.status_code == 201, r.data
    done = commit_all(client, r.data['id'], **extra) if commit else None
    return r, done


def issues(r, key=None):
    return [i for i in r.data['issues'] if key is None or i['sheet'] == key]
