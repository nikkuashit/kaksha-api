"""Reuse the school fixtures (org_a, make_client, anon_client) of the bug-fix tests."""
from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401
