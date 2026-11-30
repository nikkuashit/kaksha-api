"""
Mixins that enforce tenant (school) isolation and plan-based feature gating
on ViewSets.

TenantScopedViewSetMixin
    * Filters the queryset to the request's school. A request whose school
      couldn't be resolved sees NOTHING (unless the user is a platform
      super_admin, who may see across schools when no school is selected).
    * Adds IsSameTenant, so a user can't act inside a school that isn't theirs.
    * Sets `organization` on create. It refuses to create when no school is
      resolved, so records are never orphaned.

    Models with their own `organization` FK need nothing else. Models that
    reach a school through a parent set `tenant_lookup`:

        class ExamViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
            tenant_lookup = 'academic_year__organization'

    If the model has no `organization` field and no `tenant_lookup` is set,
    the mixin does not filter (the view must scope itself).

    Combine with feature gating like this (order matters little, both
    call super()):

        class VehicleViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin,
                             viewsets.ModelViewSet): ...

    When the serializer accepts foreign keys from the client, check they
    belong to the same school with `ensure_same_organization()`.

FeatureGatedViewSetMixin
    Gates a ViewSet behind a subscription feature flag (`required_feature`).

If you override `get_permissions()` on a ViewSet that uses either mixin, do
NOT return a fresh list - that silently drops the mixin's checks. Set
`self.permission_classes = [...]` for the action and `return
super().get_permissions()`.
"""
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.permissions import is_super_admin
from .permissions import IsSameTenant, HasFeature


def _has_field(model, name):
    try:
        model._meta.get_field(name)
        return True
    except Exception:
        return False


def scope_by_organization(queryset, request, lookup='organization'):
    """
    Filter `queryset` by the request's resolved school, following `lookup`
    as a Django field-lookup path (e.g. 'academic_year__organization').

    Fails CLOSED: if no school was resolved, a platform super_admin gets the
    unfiltered queryset (they work across schools) and everyone else gets an
    empty one.
    """
    organization = getattr(request, 'organization', None)
    if organization is None:
        user = getattr(request, 'user', None)
        return queryset if is_super_admin(user) else queryset.none()
    return queryset.filter(**{lookup: organization})


def require_organization(request):
    """The request's resolved school, or raise 403/400. Use in custom APIViews."""
    organization = getattr(request, 'organization', None)
    if organization is None:
        if is_super_admin(getattr(request, 'user', None)):
            raise ValidationError({'detail': 'Select a school (X-Org-Slug header) first.'})
        raise PermissionDenied('No school could be resolved for this request.')
    return organization


def ensure_same_organization(request, *objects, attr='organization_id'):
    """
    Raise ValidationError if any of `objects` belongs to a different school
    than the request's. None values are ignored. `attr` is the attribute that
    holds the owning organization id (dotted paths allowed, e.g.
    'academic_year.organization_id'). Objects with no value for it are skipped.
    """
    organization = getattr(request, 'organization', None)
    if organization is None:
        return
    for obj in objects:
        if obj is None:
            continue
        value = obj
        for part in attr.split('.'):
            value = getattr(value, part, None)
            if value is None:
                break
        if value is not None and value != organization.id:
            raise ValidationError({'detail': 'Referenced record belongs to a different school.'})


class TenantScopedViewSetMixin:
    tenant_lookup = None  # None -> 'organization' when the model has that field

    def _tenant_lookup(self, model):
        if self.tenant_lookup:
            return self.tenant_lookup
        return 'organization' if _has_field(model, 'organization') else None

    def get_queryset(self):
        base = getattr(super(), 'get_queryset', None)
        if base is None:
            # Plain ViewSet (no queryset concept): nothing to scope. Only
            # reached by schema generation, which probes get_queryset().
            return None
        queryset = base()
        if queryset is None:
            return queryset
        lookup = self._tenant_lookup(queryset.model)
        if lookup is None:
            return queryset
        return scope_by_organization(queryset, self.request, lookup)

    def get_permissions(self):
        permissions = super().get_permissions()
        permissions.append(IsSameTenant())
        return permissions

    def perform_create(self, serializer):
        model = getattr(getattr(serializer, 'Meta', None), 'model', None)
        if model is not None and _has_field(model, 'organization'):
            serializer.save(organization=require_organization(self.request))
        else:
            # Child models inherit their school through a parent that the
            # serializer already validated; still refuse an unresolved school.
            require_organization(self.request)
            serializer.save()


class FeatureGatedViewSetMixin:
    """
    Gates a whole ViewSet behind a subscription feature flag. Set
    `required_feature = '<key>'` (see tenants/features.py) on the ViewSet;
    this appends the HasFeature check without disturbing whatever
    permission_classes the ViewSet already declares.
    """
    required_feature = None

    def get_permissions(self):
        permissions = super().get_permissions()
        permissions.append(HasFeature())
        return permissions
