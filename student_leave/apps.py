from django.apps import AppConfig


class StudentLeaveConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'student_leave'
    verbose_name = 'Student leave requests'

    def ready(self):
        # The notification hub asks "is there an approved leave on this day?" before it raises the
        # critical absence alert. Registering is idempotent. A hub without the hook (or a renamed
        # one) must never stop the app from starting.
        try:
            from notifications.hub.leave import register_leave_checker
        except ImportError:  # pragma: no cover
            return
        from .services import approved_leave_checker
        register_leave_checker(approved_leave_checker)
