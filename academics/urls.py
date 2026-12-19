"""
URL configuration for Academics App
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    AcademicYearViewSet,
    StudentViewSet,
    ParentViewSet,
    SubjectViewSet,
    CourseViewSet,
    # Attendance ViewSets
    AttendanceSessionViewSet,
    AttendanceSettingsViewSet,
    AttendanceViewSet,
    # Grades ViewSets
    ExamTypeViewSet,
    GradingScaleViewSet,
    ExamViewSet,
    StudentMarkViewSet,
    MarkAuditLogViewSet,
    # Student Admission
    StudentAdmissionViewSet,
    # Phase A: Academic Structure
    SchoolSettingsViewSet,
    GradeTypeViewSet,
    GradeViewSet,
    SectionViewSet,
    # Phase B: Student Core
    StudentEnrollmentViewSet,
    StudentPhotoViewSet,
    # Phase C: Teacher Assignment
    ClassTeacherViewSet,
    SubjectTeacherViewSet,
    # Room Layout & Seating
    RoomLayoutViewSet,
    SeatingAssignmentViewSet,
    # Parent Dashboard
    ParentDashboardViewSet,
)

# Import exam result ViewSets
from .views_exam_results import (
    GradingSystemViewSet,
    ExamResultViewSet,
)

# Import report card and analytics ViewSets
from .views_report_cards import (
    ReportCardViewSet,
    AnalyticsViewSet,
    ParentMarksViewSet,
)

router = DefaultRouter()
# Core academics
router.register(r'academic-years', AcademicYearViewSet, basename='academic-year')
router.register(r'students', StudentViewSet, basename='student')
router.register(r'parents', ParentViewSet, basename='parent')
router.register(r'subjects', SubjectViewSet, basename='subject')
router.register(r'courses', CourseViewSet, basename='course')

# Attendance
router.register(r'attendance-sessions', AttendanceSessionViewSet, basename='attendance-session')
router.register(r'attendance-settings', AttendanceSettingsViewSet, basename='attendance-settings')
router.register(r'attendance', AttendanceViewSet, basename='attendance')

# Grades / Exams
router.register(r'exam-types', ExamTypeViewSet, basename='exam-type')
router.register(r'grading-scales', GradingScaleViewSet, basename='grading-scale')
router.register(r'exams', ExamViewSet, basename='exam')
router.register(r'student-marks', StudentMarkViewSet, basename='student-mark')
router.register(r'mark-audit-logs', MarkAuditLogViewSet, basename='mark-audit-log')

# Student Admission workflow
router.register(r'admissions', StudentAdmissionViewSet, basename='admission')

# Bulk student import (Excel/CSV)
from .views_bulk_edit import BulkEditViewSet  # noqa: E402
from .views_student_import import StudentImportViewSet  # noqa: E402
router.register(r'student-imports', StudentImportViewSet, basename='student-import')
router.register(r'bulk-edit', BulkEditViewSet, basename='bulk-edit')

# Phase A: Academic Structure (new)
router.register(r'school-settings', SchoolSettingsViewSet, basename='school-settings')
router.register(r'grade-types', GradeTypeViewSet, basename='grade-type')
router.register(r'grades', GradeViewSet, basename='grade')
router.register(r'sections', SectionViewSet, basename='section')

# Phase B: Student Core (new)
router.register(r'student-enrollments', StudentEnrollmentViewSet, basename='student-enrollment')
router.register(r'student-photos', StudentPhotoViewSet, basename='student-photo')

# Phase C: Teacher Assignment
router.register(r'class-teachers', ClassTeacherViewSet, basename='class-teacher')
router.register(r'subject-teachers', SubjectTeacherViewSet, basename='subject-teacher')

# Room Layout & Seating
router.register(r'room-layouts', RoomLayoutViewSet, basename='room-layout')
router.register(r'seating-assignments', SeatingAssignmentViewSet, basename='seating-assignment')

# Parent Dashboard
router.register(r'parent-dashboard', ParentDashboardViewSet, basename='parent-dashboard')

# Exam Results & Grading System (FR82, FR83, FR84)
router.register(r'grading-systems', GradingSystemViewSet, basename='grading-system')
router.register(r'exam-results', ExamResultViewSet, basename='exam-result')

# Report Cards, Analytics, and Parent Views
router.register(r'report-cards', ReportCardViewSet, basename='report-card')
router.register(r'analytics', AnalyticsViewSet, basename='analytics')
router.register(r'marks', ParentMarksViewSet, basename='parent-marks')

# Staff homework management (teachers/admins)
from .views_homework_staff import StaffHomeworkViewSet  # noqa: E402
router.register(r'homework', StaffHomeworkViewSet, basename='staff-homework')

from .views_student_self import StudentSelfView
from .views_student_portal import (
    StudentPortalHomeView, StudentPortalGradesView, StudentPortalAssignmentsView,
    StudentPortalSubmitView, StudentPortalAchievementsView,
)

from .views_duplicates import CheckDuplicatesView

from .views_attendance_modes import (
    AttendanceSettingsCurrentView, PeriodRosterView, MyPeriodsView, DaySummaryView,
    AbsenteesView, ChronicAbsenceView,
)

from .views_locate import StudentLocateView
from .views_guardians import (
    StudentGuardiansView, GuardianDetailView, GuardianReorderView, GuardianEndView,
    GuardianRestoreView, GuardianRestrictionView, PickupSummaryView, StudentAlertsView,
    CustomAlertListView, CustomAlertDetailView,
)

_S = 'students/<uuid:student_id>/'

urlpatterns = [
    # Guardian safety and student alerts (before the router so they are matched first)
    path(_S + 'locate/', StudentLocateView.as_view(), name='student-locate'),
    path(_S + 'guardians/', StudentGuardiansView.as_view(), name='student-guardians'),
    path(_S + 'guardians/reorder/', GuardianReorderView.as_view(), name='student-guardians-reorder'),
    path(_S + 'guardians/<uuid:guardian_id>/', GuardianDetailView.as_view(), name='student-guardian-detail'),
    path(_S + 'guardians/<uuid:guardian_id>/end/', GuardianEndView.as_view(), name='student-guardian-end'),
    path(_S + 'guardians/<uuid:guardian_id>/restore/', GuardianRestoreView.as_view(), name='student-guardian-restore'),
    path(_S + 'guardians/<uuid:guardian_id>/restriction/', GuardianRestrictionView.as_view(),
         name='student-guardian-restriction'),
    path(_S + 'pickup-summary/', PickupSummaryView.as_view(), name='student-pickup-summary'),
    path(_S + 'alerts/', StudentAlertsView.as_view(), name='student-alerts'),
    path(_S + 'custom-alerts/', CustomAlertListView.as_view(), name='student-custom-alerts'),
    path(_S + 'custom-alerts/<uuid:alert_id>/', CustomAlertDetailView.as_view(), name='student-custom-alert-detail'),
    # Attendance modes (before the router: attendance/<pk>/ would swallow these)
    path('attendance-settings/current/', AttendanceSettingsCurrentView.as_view(), name='attendance-settings-current'),
    path('attendance/period-roster/', PeriodRosterView.as_view(), name='attendance-period-roster'),
    path('attendance/my-periods/', MyPeriodsView.as_view(), name='attendance-my-periods'),
    path('attendance/day-summary/', DaySummaryView.as_view(), name='attendance-day-summary'),
    path('attendance/absentees/', AbsenteesView.as_view(), name='attendance-absentees'),
    path('attendance/chronic-absence/', ChronicAbsenceView.as_view(), name='attendance-chronic-absence'),
    path('students/check-duplicates/', CheckDuplicatesView.as_view(), name='student-check-duplicates'),
    # A student's own profile. Must come before the router, whose students/<pk>/ route would swallow 'me'.
    path('students/me/', StudentSelfView.as_view(), name='student-self'),
    path('student-portal/home/', StudentPortalHomeView.as_view(), name='student-portal-home'),
    path('student-portal/grades/', StudentPortalGradesView.as_view(), name='student-portal-grades'),
    path('student-portal/assignments/', StudentPortalAssignmentsView.as_view(), name='student-portal-assignments'),
    path('student-portal/assignments/<str:pk>/submit/', StudentPortalSubmitView.as_view(),
         name='student-portal-assignment-submit'),
    path('student-portal/achievements/', StudentPortalAchievementsView.as_view(), name='student-portal-achievements'),
    path('', include(router.urls)),
    # Custom URL patterns for ViewSet actions
    path('report-cards/<uuid:student_id>/', ReportCardViewSet.as_view({'get': 'get_report_card'}), name='report-card-detail'),
    path('analytics/class/<uuid:section_id>/', AnalyticsViewSet.as_view({'get': 'class_analytics'}), name='analytics-class'),
    path('analytics/student/<uuid:student_id>/', AnalyticsViewSet.as_view({'get': 'student_performance_trends'}), name='analytics-student'),
    path('marks/my_child/<uuid:student_id>/', ParentMarksViewSet.as_view({'get': 'view_child_marks'}), name='marks-my-child'),
]
