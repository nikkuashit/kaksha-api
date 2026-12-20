"""
The academic year a person has chosen to LOOK AT (the year switcher in the web header), carried in the header
``X-Academic-Year: <year id>``.

* The header is only a viewing choice. It names a year of THIS school or it is ignored (a foreign or unknown id never
  errors and never leaks anything).
* While a PAST year (not the school's current one) is chosen, every write is refused (``past_year_read_only``): old
  records are a history, not a workspace. A short list of person-level paths stays writable (sign-in, own profile,
  support, notification read marks, pinned pages and saved views).
* On the list screens that are year-aware, the chosen year becomes the default ``academic_year`` filter when the
  request did not name one (an explicit parameter always wins).
* No header, or the current year: nothing changes for any endpoint.
"""
import uuid

from django.http import JsonResponse

SAFE = ('GET', 'HEAD', 'OPTIONS')

# Writes that stay allowed while a past year is open: they are about the person, not the school's year.
WRITABLE_PREFIXES = (
    '/auth/', '/accounts/users/me', '/accounts/users/change-password', '/accounts/favorites/', '/accounts/saved-views/',
    '/support/', '/notifications/notifications/', '/notifications/preferences/', '/notifications/devices/',
    '/search/', '/health/',
)

# List endpoints that take an academic-year filter, and the name of that filter.
LIST_FILTERS = {
    '/academics/attendance/': 'academic_year',
    '/academics/exams/': 'academic_year',
    '/academics/sections/': 'academic_year',
    '/academics/grades/': 'academic_year',
    '/academics/students/': 'academic_year',
    '/fees/structures/': 'academic_year',
    '/fees/student-fees/': 'academic_year',
    '/transport/student-assignments/': 'academic_year',
    '/timetable/templates/': 'academic_year',
}
SCOPED_PARAMS = ('academic_year', 'academic_year_id')


def requested_year(request):
    """The AcademicYear named by the header, if it belongs to the request's school; else None."""
    raw = request.META.get('HTTP_X_ACADEMIC_YEAR', '').strip()
    organization = getattr(request, 'organization', None)
    if not raw or organization is None:
        return None
    try:
        year_id = uuid.UUID(raw)
    except ValueError:
        return None
    from .models import AcademicYear
    return AcademicYear.all_objects.filter(pk=year_id, organization=organization).first()


def year_is_past(request, year_id):
    """True when `year_id` is a year of this school that is not the current one."""
    from .models import AcademicYear
    organization = getattr(request, 'organization', None)
    try:
        year = AcademicYear.all_objects.filter(pk=year_id, organization=organization).first()
    except Exception:
        return False
    return bool(year is not None and not year.is_current)


class YearScopeMiddleware:
    """Runs after TenantMiddleware (needs ``request.organization``)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.academic_year = None
        if request.META.get('HTTP_X_ACADEMIC_YEAR'):
            year = requested_year(request)
            if year is not None and not year.is_current:
                request.academic_year = year
                if request.method not in SAFE and not request.path.startswith(WRITABLE_PREFIXES):
                    return JsonResponse(
                        {'detail': 'This year is closed for changes. Switch back to the current year to edit.',
                         'code': 'past_year_read_only'}, status=403)
                if request.method == 'GET':
                    param = LIST_FILTERS.get(request.path)
                    if param and not any(p in request.GET for p in SCOPED_PARAMS):
                        query = request.GET.copy()
                        query[param] = str(year.pk)
                        request.GET = query
                        request.META['QUERY_STRING'] = query.urlencode()
        return self.get_response(request)
