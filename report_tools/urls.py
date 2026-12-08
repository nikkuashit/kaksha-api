from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AbsenteeReportViewSet, ActiveBannersView, BannerViewSet, ChronicSummaryView, CustomListViewSet,
    ReportJobViewSet,
)

router = DefaultRouter()
router.register(r'absentee', AbsenteeReportViewSet, basename='absentee-report')
router.register(r'custom-lists', CustomListViewSet, basename='custom-list')
router.register(r'jobs', ReportJobViewSet, basename='report-job')
router.register(r'banners', BannerViewSet, basename='system-banner')

urlpatterns = [
    path('banners-active/', ActiveBannersView.as_view(), name='banners-active'),
    path('chronic-summary/', ChronicSummaryView.as_view(), name='chronic-summary'),
] + router.urls
