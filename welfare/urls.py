from rest_framework.routers import DefaultRouter

from .views import (
    ScholarshipViewSet, StudentCategoryViewSet, StudentScholarshipViewSet, WelfareReportViewSet,
)

router = DefaultRouter()
router.register(r'student-categories', StudentCategoryViewSet, basename='student-category')
router.register(r'scholarships', ScholarshipViewSet, basename='scholarship')
router.register(r'awards', StudentScholarshipViewSet, basename='scholarship-award')
router.register(r'reports', WelfareReportViewSet, basename='welfare-report')

urlpatterns = router.urls
