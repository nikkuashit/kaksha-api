from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import ParentChildrenSummaryView, StudentLeaveRequestViewSet

router = SimpleRouter()
router.register(r'requests', StudentLeaveRequestViewSet, basename='student-leave-request')

urlpatterns = [
    path('parent/children-summary/', ParentChildrenSummaryView.as_view(), name='student-leave-children-summary'),
    *router.urls,
]
