"""
Reports App URLs
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    ReportTemplateViewSet,
    GeneratedReportViewSet,
    StudentReportViewSet,
    AttendanceReportViewSet,
    FeeReportViewSet,
    AcademicReportViewSet,
    DashboardViewSet,
    ReportCardTemplateViewSet,
    ReportCardViewSet,
)

from .exports import ReportExportViewSet

router = DefaultRouter()

# Report template and generated report management
router.register(r'templates', ReportTemplateViewSet, basename='report-template')
router.register(r'generated', GeneratedReportViewSet, basename='generated-report')

# Report generation endpoints
router.register(r'student-reports', StudentReportViewSet, basename='student-report')
router.register(r'attendance-reports', AttendanceReportViewSet, basename='attendance-report')
router.register(r'fee-reports', FeeReportViewSet, basename='fee-report')
router.register(r'academic-reports', AcademicReportViewSet, basename='academic-report')
router.register(r'export', ReportExportViewSet, basename='report-export')
router.register(r'dashboard', DashboardViewSet, basename='dashboard')

# Report card endpoints (FR86-FR99)
router.register(r'report-card-templates', ReportCardTemplateViewSet, basename='report-card-template')
router.register(r'report-cards', ReportCardViewSet, basename='report-card')

urlpatterns = [
    path('', include(router.urls)),
]
