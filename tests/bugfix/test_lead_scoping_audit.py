"""
Structural guards for school isolation, checked against the real URL config.

1. A viewset on a school-scoped model (TenantScopedModel) must use
   TenantScopedViewSetMixin, otherwise it is unscoped.
2. A class-level `queryset` must never carry a baked-in school filter.
"""
from django.urls import URLPattern, URLResolver, get_resolver

from tenants.mixins import TenantScopedViewSetMixin
from tenants.models import TenantScopedModel


def _view_classes():
    seen = {}

    def walk(patterns):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns)
            elif isinstance(p, URLPattern):
                cls = getattr(p.callback, 'cls', None) or getattr(p.callback, 'view_class', None)
                if cls is not None:
                    seen[cls] = True

    walk(get_resolver().url_patterns)
    return [c for c in seen if c.__module__.split('.')[0] not in
            ('django', 'rest_framework', 'dj_rest_auth', 'drf_yasg', 'allauth', 'rest_framework_simplejwt')]


def _queryset_model(view):
    qs = getattr(view, 'queryset', None)
    if qs is not None and hasattr(qs, 'model'):
        return qs.model
    return None


def test_every_viewset_on_a_scoped_model_uses_the_tenant_mixin():
    missing = []
    for view in _view_classes():
        model = _queryset_model(view)
        if model is None or not issubclass(model, TenantScopedModel):
            continue
        if not issubclass(view, TenantScopedViewSetMixin):
            missing.append(f'{view.__module__}.{view.__name__} ({model.__name__})')
    assert not missing, 'Unscoped viewsets on school-scoped models:\n  ' + '\n  '.join(sorted(missing))


def test_class_level_querysets_have_no_baked_in_school_filter():
    baked = []
    for view in _view_classes():
        qs = getattr(view, 'queryset', None)
        if qs is None or not hasattr(qs, 'query'):
            continue
        if 'organization' in str(qs.query.where):
            baked.append(f'{view.__module__}.{view.__name__}')
    assert not baked, 'Class-level queryset carries an organization filter: ' + ', '.join(sorted(baked))
