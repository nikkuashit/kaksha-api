from rest_framework.routers import DefaultRouter

from .views import HouseEventViewSet, HousePointViewSet, HouseViewSet, StudentHouseViewSet

router = DefaultRouter()
router.register(r'houses', HouseViewSet, basename='house')
router.register(r'memberships', StudentHouseViewSet, basename='house-membership')
router.register(r'points', HousePointViewSet, basename='house-point')
router.register(r'events', HouseEventViewSet, basename='house-event')

urlpatterns = router.urls
