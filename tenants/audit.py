"""Audit trail (FR161-FR166).

Public contract (other apps import this, guarded):

    record_audit(request_or_user, organization, action, obj,
                 before=None, after=None, extra=None) -> AuditLog | None

It NEVER raises: an audit failure is logged and the request carries on.
`before`/`after` are dicts; when both are given only the CHANGED keys are stored.
Secrets are dropped and ID numbers masked (see DENY_FIELD_PARTS / MASK_FIELD_PARTS).
`request_or_user` may be an HttpRequest/DRF Request, a User, a UserProfile or
None (management commands).

Automatic coverage: models listed in REGISTRY are audited by generic signals
(pre_save captures `before`, post_save / post_delete write). No middleware
inspects request bodies; AuditContextMiddleware only remembers the current
request in a contextvar so the signals can learn who/IP/request id.

Not audited, on purpose:
  * the demo organisation (slug `demo-academy`, read-only sandbox, reseeded often);
  * anything inside `audit_suspended()` (seed / backfill / demo-reset commands);
  * QuerySet.update() / bulk_create / bulk_update (no signals fire). Import
    commits write one summary row via `audit_batch()` / record_audit instead.
"""
import contextvars
import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Optional

from django.apps import apps
from django.conf import settings
from django.db import models
from django.db.models import F
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save

logger = logging.getLogger("kaksha.audit")

# --------------------------------------------------------------------------- #
# Masking
# --------------------------------------------------------------------------- #
# Field names containing any of these are never stored (value replaced by a marker).
DENY_FIELD_PARTS = (
    "password", "passwd", "token", "secret", "api_key", "apikey", "authorization",
    "otp", "private_key", "credential", "cvv", "pin_code_hash",
)
# Field names containing any of these are stored masked (last 4 characters only).
MASK_FIELD_PARTS = (
    "aadhaar", "aadhar", "id_proof", "id_number", "passport", "pan_number",
    "ssn", "account_number", "bank_account", "ifsc_secret",
)
REDACTED = "[redacted]"
FILE_MARKER = "[file]"
MAX_VALUE_LEN = 300
# Fields that are bookkeeping noise, never part of a diff.
NOISE_FIELDS = {"created_at", "updated_at", "modified_at", "modified", "last_login"}


def mask_value(value):
    """'123456789012' -> '********9012'. Short or empty values become '****'."""
    s = str(value) if value is not None else ""
    if not s:
        return s
    if len(s) <= 4:
        return "****"
    return "*" * (len(s) - 4) + s[-4:]


def _field_kind(name):
    n = name.lower()
    if any(p in n for p in DENY_FIELD_PARTS):
        return "deny"
    if any(p in n for p in MASK_FIELD_PARTS):
        return "mask"
    return None


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[binary]"
    if hasattr(value, "name") and hasattr(value, "storage"):  # FieldFile
        return FILE_MARKER if value.name else ""
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in list(value)[:50]]
    if isinstance(value, dict):
        return {str(k): sanitize_value(str(k), v) for k, v in list(value.items())[:50]}
    s = str(value)
    return s if len(s) <= MAX_VALUE_LEN else s[:MAX_VALUE_LEN] + "..."


def sanitize_value(name, value):
    kind = _field_kind(name)
    if kind == "deny":
        return REDACTED
    if kind == "mask":
        return mask_value(value)
    return _json_safe(value)


def sanitize_dict(data):
    if not data:
        return {}
    return {str(k): sanitize_value(str(k), v) for k, v in dict(data).items()}


def diff_dicts(before, after):
    """Only the keys whose value differs; returns (before_changed, after_changed)."""
    b, a = {}, {}
    for key in set(before) | set(after):
        bv, av = before.get(key), after.get(key)
        if bv != av:
            if key in before:
                b[key] = bv
            if key in after:
                a[key] = av
    return b, a


# --------------------------------------------------------------------------- #
# Context: current request, suspension, batching
# --------------------------------------------------------------------------- #
_current_request = contextvars.ContextVar("audit_current_request", default=None)
_current_actor = contextvars.ContextVar("audit_current_actor", default=None)
_suspended = contextvars.ContextVar("audit_suspended", default=0)
_batch = contextvars.ContextVar("audit_batch", default=None)


class AuditContextMiddleware:
    """O(1): remembers the request for the duration of the call. Does not read bodies."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _current_request.set(request)
        try:
            return self.get_response(request)
        finally:
            _current_request.reset(token)


@contextmanager
def audit_suspended():
    """No audit rows are written inside this block (seeding, backfills, demo reset)."""
    token = _suspended.set(_suspended.get() + 1)
    try:
        yield
    finally:
        _suspended.reset(token)


@contextmanager
def audit_actor(user):
    """Attribute signal-driven rows to `user` (management commands, background jobs)."""
    token = _current_actor.set(user)
    try:
        yield
    finally:
        _current_actor.reset(token)


@contextmanager
def audit_batch(request_or_user=None, label="bulk operation", organization=None, extra=None):
    """Collapse every automatic audit write inside the block into ONE summary row
    (action 'bulk') with per-model counts, e.g. marking attendance for a class."""
    state = {"counts": {}, "organization": organization}
    token = _batch.set(state)
    try:
        yield state
    finally:
        _batch.reset(token)
        counts = state["counts"]
        if counts:
            payload = dict(extra or {})
            payload["label"] = label
            payload["counts"] = {f"{m}:{a}": n for (m, a), n in counts.items()}
            record_audit(
                request_or_user if request_or_user is not None else _current_request.get(),
                state["organization"], "bulk", f"bulk:{label}", extra=payload,
            )


# --------------------------------------------------------------------------- #
# Request metadata
# --------------------------------------------------------------------------- #
def _http_request(request_or_user):
    """The underlying Django request when given a request (DRF or plain), else None."""
    if request_or_user is None:
        return None
    inner = getattr(request_or_user, "_request", None)
    if inner is not None:
        return inner
    if hasattr(request_or_user, "META"):
        return request_or_user
    return None


def get_client_ip(request):
    """REMOTE_ADDR, unless AUDIT_TRUST_X_FORWARDED_FOR is on (we sit behind a proxy that
    sets it); then the left-most X-Forwarded-For entry."""
    meta = getattr(request, "META", None) or {}
    if getattr(settings, "AUDIT_TRUST_X_FORWARDED_FOR", False):
        fwd = meta.get("HTTP_X_FORWARDED_FOR", "")
        first = fwd.split(",")[0].strip() if fwd else ""
        if first:
            return first
    return meta.get("REMOTE_ADDR") or None


def get_request_id(request):
    """Same id the exception handler reports in X-Request-ID."""
    if request is None:
        return ""
    rid = getattr(request, "_request_id", None)
    if rid:
        return rid
    rid = (request.META.get("HTTP_X_REQUEST_ID") or "").strip()[:64] or uuid.uuid4().hex[:12]
    try:
        request._request_id = rid
    except Exception:  # pragma: no cover
        pass
    return rid


def _resolve_actor(request_or_user, http_request):
    """Return a UserProfile or None."""
    candidate = request_or_user
    if http_request is not None:
        candidate = getattr(request_or_user, "user", None)
        if candidate is None or not getattr(candidate, "is_authenticated", False):
            candidate = _current_actor.get()
    if candidate is None:
        return None
    if candidate.__class__.__name__ == "UserProfile":
        return candidate
    if not getattr(candidate, "is_authenticated", True):
        return None
    try:
        return getattr(candidate, "profile", None)
    except Exception:
        return None


def _object_info(obj):
    """(model label, id string, repr) for a model instance, a (label, id) tuple or a string."""
    if obj is None:
        return "", "", ""
    if isinstance(obj, models.Model):
        try:
            text = str(obj)
        except Exception:
            text = f"{obj._meta.object_name} {obj.pk}"
        return obj._meta.label, str(obj.pk) if obj.pk is not None else "", text[:255]
    if isinstance(obj, (tuple, list)) and len(obj) >= 2:
        return str(obj[0]), str(obj[1]), (str(obj[2]) if len(obj) > 2 else "")[:255]
    return "", "", str(obj)[:255]


_demo_cache = {}


def _is_demo(organization):
    """True for the demo school. Org ids are cached (a school's slug never changes in practice)."""
    if not organization:
        return False
    try:
        from .demo import DEMO_ORG_SLUG
        slug = getattr(organization, "slug", None)
        if slug is not None:
            return slug == DEMO_ORG_SLUG
        pk = getattr(organization, "pk", organization)
        if pk not in _demo_cache:
            from .models import Organization
            _demo_cache[pk] = Organization.objects.filter(pk=pk, slug=DEMO_ORG_SLUG).exists()
        return _demo_cache[pk]
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# The public function
# --------------------------------------------------------------------------- #
def _platform_tag(http_request):
    """{'platform_user', 'platform_role'} when the request's user is the owner or a company team member."""
    try:
        user = getattr(http_request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            return None
        from platform_ops.capabilities import platform_role
        role = platform_role(user)
        return {"platform_user": user.get_username(), "platform_role": role} if role else None
    except Exception:
        return None


def record_audit(request_or_user, organization, action, obj, before=None, after=None, extra=None):
    """Write one audit row. Returns the AuditLog or None (suspended, demo org, or failure)."""
    try:
        if _suspended.get():
            return None
        if _is_demo(organization):
            return None
        from .models import AuditLog

        http_request = _http_request(request_or_user)
        actor = _resolve_actor(request_or_user, http_request)
        model_label, object_id, object_repr = _object_info(obj)

        if organization is None and actor is not None:
            organization = getattr(actor, "organization", None)
        if organization is None and http_request is not None:
            organization = getattr(http_request, "organization", None)
        if _is_demo(organization):
            return None

        if actor is not None and getattr(actor, "role", None) == "group_admin":
            # "acted by group admin X": the row belongs to the school's log, the actor is the
            # group admin, and extra says so explicitly (and in which group role).
            from .context import get_group_access
            access = get_group_access()
            extra = {
                **(extra or {}),
                "acted_by_group_admin": getattr(getattr(actor, "user", None), "username", "") or "",
                "group_role": access.role if access is not None else "",
                "group_id": str(access.group_id) if access is not None else "",
            }

        # Anything done by the platform owner or company staff is tagged with WHO, so the company console can list
        # every platform-level action (team, settings, templates, pricing, two-factor) from one place.
        tag = _platform_tag(http_request)
        if tag:
            extra = {**tag, **(extra or {})}

        b, a = before, after
        if b is not None and a is not None:
            b, a = diff_dicts(dict(b), dict(a))
        b = sanitize_dict(b) if b is not None else None
        a = sanitize_dict(a) if a is not None else None
        changes = {"before": b or {}, "after": a or {}}
        if extra:
            changes["extra"] = sanitize_dict(extra)

        org_id = getattr(organization, "pk", organization)
        return AuditLog.objects.create(
            organization_id=org_id,
            user=actor,
            action=str(action)[:50],
            model_name=model_label[:100],
            object_id=object_id[:64],
            object_repr=object_repr,
            changes=changes,
            ip_address=get_client_ip(http_request) if http_request is not None else None,
            user_agent=((http_request.META.get("HTTP_USER_AGENT", "") if http_request is not None else "") or "")[:500],
            request_id=get_request_id(http_request) if http_request is not None else "",
        )
    except Exception:
        logger.exception("audit write failed (action=%s)", action)
        return None


# --------------------------------------------------------------------------- #
# Registry + signals
# --------------------------------------------------------------------------- #
@dataclass
class Registered:
    label: str
    org_path: Optional[str] = None            # lookup from the row to organization id; None = own `organization_id`
    track: Optional[tuple] = None             # field allow-list (None = all concrete fields)
    exclude: tuple = ()
    update_only_if: Optional[tuple] = None    # updates are logged only when one of these fields changed
    action_for: Optional[Callable] = None     # (created, before, after) -> action name
    skip_create: bool = False
    _fields: list = field(default_factory=list, repr=False)

    def fields(self, model):
        if not self._fields:
            for f in model._meta.concrete_fields:
                if f.name in NOISE_FIELDS or f.name in self.exclude:
                    continue
                if getattr(f, "auto_now", False) or getattr(f, "auto_now_add", False):
                    continue
                if self.track is not None and f.name not in self.track:
                    continue
                self._fields.append(f)
        return self._fields


def _publish_action(created, before, after):
    if created:
        return "create"
    if "is_published" in after:
        return "publish" if after["is_published"] else "unpublish"
    return "update"


def _leave_action(created, before, after):
    if not created and "status" in after:
        return "decision"
    return "create" if created else "update"


def _status_action(created, before, after):
    if not created and "status" in after:
        return "status_change"
    return "create" if created else "update"


def _certificate_action(created, before, after):
    if created:
        return "issue"
    if after.get("is_valid") is False:
        return "revoke"
    return "update"


REGISTRY = {r.label: r for r in [
    Registered("academics.Student"),
    Registered("academics.Parent"),
    Registered("academics.StudentParent", org_path="student__organization_id"),
    Registered("accounts.UserProfile",
               track=("role", "organization", "is_demo", "must_change_password", "user"),
               update_only_if=("role", "organization", "is_demo", "must_change_password")),
    Registered("hr.EmployeeProfile"),
    Registered("fees.StudentFee", org_path="student__organization_id"),
    Registered("fees.FeePayment", org_path="student_fee__student__organization_id"),
    Registered("fees.FeeStructure", org_path="academic_year__organization_id"),
    Registered("fees.FeeDiscount"),
    Registered("academics.StudentMark", org_path="student__organization_id"),
    Registered("academics.ExamResult", org_path="student__organization_id",
               action_for=_publish_action),
    Registered("academics.Attendance", org_path="student__organization_id"),
    Registered("academics.Exam", org_path="academic_year__organization_id",
               action_for=_publish_action),
    Registered("hr.LeaveRequest", org_path="employee__organization_id", action_for=_leave_action),
    Registered("id_cards.IDCard", update_only_if=("status",), action_for=_status_action),
    Registered("student_certificates.Certificate", org_path="student__organization_id",
               track=("certificate_number", "student", "template", "issued_date", "valid_until",
                      "is_valid", "revoked_at", "revoked_by", "revocation_reason", "issued_by"),
               update_only_if=("is_valid", "revoked_at", "revocation_reason", "valid_until"),
               action_for=_certificate_action),
]}


def register(label, **kwargs):
    """Add a model to the automatic audit set (other apps may call this)."""
    REGISTRY[label] = Registered(label, **kwargs)


def _norm(f, v):
    """File fields are compared/stored by stored path only (never contents)."""
    if isinstance(f, models.FileField):
        return getattr(v, "name", v) or ""
    return v


def _snapshot(entry, instance):
    return {f.name: _norm(f, f.value_from_object(instance)) for f in entry.fields(instance.__class__)}


def _org_id_of(entry, instance):
    if entry.org_path is None:
        return getattr(instance, "organization_id", None)
    return None


def _fetch_before(entry, instance):
    """One query: the stored row (tracked fields) plus its organization id."""
    model = instance.__class__
    fields = entry.fields(model)
    qs = model._base_manager.filter(pk=instance.pk)
    names = [f.attname for f in fields]
    if entry.org_path:
        qs = qs.annotate(_audit_org=F(entry.org_path))
        names.append("_audit_org")
    row = qs.values(*names).first()
    if row is None:
        return None, None
    org = row.pop("_audit_org", None)
    snap = {f.name: _norm(f, row[f.attname]) for f in fields}
    return snap, org


def _lookup_org(entry, instance):
    if entry.org_path is None:
        return getattr(instance, "organization_id", None)
    return (instance.__class__._base_manager.filter(pk=instance.pk)
            .values_list(entry.org_path, flat=True).first())


def _emit(instance, entry, created, before, after, org_id, deleted=False):
    if _suspended.get():
        return
    if org_id is None:
        return
    batch = _batch.get()
    if batch is not None:
        key = (entry.label, "delete" if deleted else "create" if created else "update")
        batch["counts"][key] = batch["counts"].get(key, 0) + 1
        batch["organization"] = batch["organization"] or org_id
        return
    if deleted:
        action, b, a = "delete", before, {}
    else:
        b, a = diff_dicts(before or {}, after)
        if created:
            a = {k: v for k, v in a.items() if v not in (None, "", [], {})}
            b = {}
        elif not b and not a:
            return
        action = entry.action_for(created, b, a) if entry.action_for else ("create" if created else "update")
    record_audit(_current_request.get() or _current_actor.get(), org_id, action, instance,
                 before=b, after=a)


def _on_pre_save(sender, instance, raw=False, **kwargs):
    entry = REGISTRY.get(sender._meta.label)
    if entry is None or raw or _suspended.get():
        return
    try:
        instance._audit_before = None
        instance._audit_org = None
        if not instance._state.adding and instance.pk is not None:
            instance._audit_before, instance._audit_org = _fetch_before(entry, instance)
    except Exception:
        logger.exception("audit pre_save failed for %s", sender._meta.label)


def _on_post_save(sender, instance, created, raw=False, **kwargs):
    entry = REGISTRY.get(sender._meta.label)
    if entry is None or raw or _suspended.get():
        return
    try:
        before = getattr(instance, "_audit_before", None)
        if created and entry.skip_create:
            return
        if not created and before is None:
            created = True  # row did not exist before (e.g. explicit pk): treat as create
        after = _snapshot(entry, instance)
        if not created and entry.update_only_if:
            changed = {k for k in after if after[k] != before.get(k)}
            if not changed.intersection(entry.update_only_if):
                return
        org = getattr(instance, "_audit_org", None)
        if org is None:
            org = _lookup_org(entry, instance)
        _emit(instance, entry, created, before, after, org)
    except Exception:
        logger.exception("audit post_save failed for %s", sender._meta.label)
    finally:
        instance._audit_before = None
        instance._audit_org = None


def _on_pre_delete(sender, instance, **kwargs):
    entry = REGISTRY.get(sender._meta.label)
    if entry is None or _suspended.get():
        return
    try:
        instance._audit_org = _lookup_org(entry, instance)
    except Exception:
        logger.exception("audit pre_delete failed for %s", sender._meta.label)


def _on_post_delete(sender, instance, **kwargs):
    entry = REGISTRY.get(sender._meta.label)
    if entry is None or _suspended.get():
        return
    try:
        _emit(instance, entry, False, _snapshot(entry, instance), {},
              getattr(instance, "_audit_org", None), deleted=True)
    except Exception:
        logger.exception("audit post_delete failed for %s", sender._meta.label)


def connect_signals():
    pre_save.connect(_on_pre_save, dispatch_uid="audit_pre_save")
    post_save.connect(_on_post_save, dispatch_uid="audit_post_save")
    pre_delete.connect(_on_pre_delete, dispatch_uid="audit_pre_delete")
    post_delete.connect(_on_post_delete, dispatch_uid="audit_post_delete")


# --------------------------------------------------------------------------- #
# Sign-in events
# --------------------------------------------------------------------------- #
SIGN_IN_ACTIONS = ("login", "login_failed", "logout", "password_change")


def _profile_for_username(name):
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    User = get_user_model()
    user = User.objects.filter(Q(username__iexact=name) | Q(email__iexact=name)).first() if name else None
    return user


def record_sign_in_event(request, action, user=None, username="", reason=""):
    """login / login_failed / logout / password_change. Never raises."""
    try:
        if user is None and username:
            user = _profile_for_username(username)
        profile = getattr(user, "profile", None) if user is not None else None
        org = getattr(profile, "organization", None) if profile else None
        if org is None:
            org = getattr(_http_request(request), "organization", None)
        extra = {}
        if username:
            extra["username"] = username[:150]
        if reason:
            extra["reason"] = reason
        obj = profile if profile is not None else ("accounts.UserProfile", "", username[:150])
        return record_audit(request, org, action, obj, extra=extra or None) if profile is None \
            else _record_with_actor(request, org, action, profile, extra)
    except Exception:
        logger.exception("sign-in audit failed")
        return None


def _record_with_actor(request, org, action, profile, extra):
    """record_audit but attributing the row to `profile` (anonymous request at login time)."""
    with audit_actor(profile):
        return record_audit(request, org, action, profile, extra=extra or None)


def suspend_audit(fn):
    """Decorator form of audit_suspended() for seed / backfill command handlers."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with audit_suspended():
            return fn(*args, **kwargs)
    return wrapper
