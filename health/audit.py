"""Guarded audit hook (tenants.audit is owned by another workstream).

Health VALUES are never passed to the audit trail, only field names."""
try:  # pragma: no cover - depends on the other workstream
    from tenants.audit import record_audit as _record_audit
except Exception:  # noqa: BLE001
    _record_audit = None


def audit(request, organization, action, obj, extra=None):
    if _record_audit is None:
        return
    try:
        _record_audit(request, organization, action, obj, extra=extra)
    except Exception:  # noqa: BLE001  audit must not break the request
        import logging
        logging.getLogger(__name__).exception('health audit failed')
