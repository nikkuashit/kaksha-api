"""
URL configuration for Timetable App
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views_matrix import MatrixView
from .views import (
    PeriodViewSet,
    TimetableTemplateViewSet,
    TimetableEntryViewSet,
    SubstitutionEntryViewSet,
)

router = DefaultRouter()
router.register(r'periods', PeriodViewSet, basename='period')
router.register(r'templates', TimetableTemplateViewSet, basename='timetable-template')
router.register(r'entries', TimetableEntryViewSet, basename='timetable-entry')
router.register(r'substitutions', SubstitutionEntryViewSet, basename='substitution')

urlpatterns = [
    path('matrix/', MatrixView.as_view(), name='timetable-matrix'),
    path('', include(router.urls)),
]
