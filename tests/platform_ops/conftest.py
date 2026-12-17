"""Reuse the school fixtures (org_a, make_client, anon_client) of the bug-fix tests."""
import pytest

from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401


@pytest.fixture(autouse=True)
def _two_factor_off_by_default(settings):
    """The company console tests are about roles and capabilities; the 2FA tests switch the requirement back on."""
    settings.PLATFORM_REQUIRE_2FA = False
