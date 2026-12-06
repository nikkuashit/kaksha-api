"""Existing plans must keep working when new feature keys are added."""
import importlib

import pytest

from tenants.models import SubscriptionPlan


@pytest.mark.django_db
def test_backfill_turns_new_modules_on_for_an_old_plan_and_keeps_explicit_choices():
    old = SubscriptionPlan.objects.create(
        name='Old', slug='old-plan', price=0,
        features={'transport': True, 'hr': False})
    migration = importlib.import_module('tenants.migrations.0002_backfill_new_feature_keys')
    from django.apps import apps
    migration.backfill(apps, None)
    old.refresh_from_db()
    assert old.features['workflows'] is True
    assert old.features['timetable'] is True
    assert old.features['reports'] is True
    assert old.features['hr'] is False  # an explicit choice is never overridden
    assert old.features['transport'] is True


@pytest.mark.django_db
def test_backfill_is_idempotent_and_respects_an_explicit_off():
    plan = SubscriptionPlan.objects.create(
        name='Lite', slug='lite-plan', price=0, features={'workflows': False})
    migration = importlib.import_module('tenants.migrations.0002_backfill_new_feature_keys')
    from django.apps import apps
    migration.backfill(apps, None)
    migration.backfill(apps, None)
    plan.refresh_from_db()
    assert plan.features['workflows'] is False
