"""
Is there an approved leave for a student on a day?

The codebase has no student/parent leave model yet (hr.LeaveRequest is for employees), so
the default answer is "no leave". When a student-leave feature ships, register a checker:

    from notifications.hub.leave import register_leave_checker
    register_leave_checker(lambda student, day: StudentLeave.objects.filter(...).exists())
"""
_checkers = []


def register_leave_checker(fn):
    if fn not in _checkers:
        _checkers.append(fn)
    return fn


def has_approved_leave(student, day):
    for fn in _checkers:
        try:
            if fn(student, day):
                return True
        except Exception:  # a broken checker must not silence a safety alert: treat as no leave
            import logging
            logging.getLogger(__name__).exception('leave checker failed')
    return False
