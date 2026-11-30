# URLs
"""
URL Configuration for Inventory App
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    AssetCategoryViewSet,
    AssetLocationViewSet,
    AssetViewSet,
    AssetMaintenanceViewSet,
    AssetTransferViewSet
)

# Create router and register viewsets
router = DefaultRouter()
router.register(r'categories', AssetCategoryViewSet, basename='assetcategory')
router.register(r'locations', AssetLocationViewSet, basename='assetlocation')
router.register(r'assets', AssetViewSet, basename='asset')
router.register(r'maintenance', AssetMaintenanceViewSet, basename='assetmaintenance')
router.register(r'transfers', AssetTransferViewSet, basename='assettransfer')

urlpatterns = [
    path('', include(router.urls)),
]
