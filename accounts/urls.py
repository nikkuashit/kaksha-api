"""URL Configuration for Accounts App"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import RoleViewSet, UserViewSet
from .views_prefs import FavoritesView, SavedViewDetailView, SavedViewsView

# Create router and register viewsets
router = DefaultRouter()
router.register(r'users', UserViewSet, basename='user')
router.register(r'roles', RoleViewSet, basename='role')

urlpatterns = [
    path('saved-views/', SavedViewsView.as_view(), name='saved-views'),
    path('saved-views/<uuid:pk>/', SavedViewDetailView.as_view(), name='saved-view'),
    path('favorites/', FavoritesView.as_view(), name='favorites'),
    path('', include(router.urls)),
]
