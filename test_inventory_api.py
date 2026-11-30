"""
Test Inventory API endpoints
Run with: pipenv run python test_inventory_api.py
"""

import django
import os

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from inventory.models import AssetCategory, AssetLocation, Asset
from inventory.serializers import AssetCategorySerializer, AssetSerializer


def test_inventory_api():
    print("Testing Inventory API Models and Serializers...\n")

    # Test Categories
    print("1. Testing Asset Categories:")
    categories = AssetCategory.objects.all()
    print(f"   Total categories: {categories.count()}")
    serializer = AssetCategorySerializer(categories, many=True)
    for cat in serializer.data[:3]:
        print(f"   - {cat['code']}: {cat['name']} (Assets: {cat['asset_count']})")

    # Test Locations
    print("\n2. Testing Asset Locations:")
    locations = AssetLocation.objects.all()
    print(f"   Total locations: {locations.count()}")
    for loc in locations[:3]:
        print(f"   - {loc.full_location} (Type: {loc.location_type})")

    # Test Assets
    print("\n3. Testing Assets:")
    assets = Asset.objects.all()
    print(f"   Total assets: {assets.count()}")
    for asset in assets[:5]:
        print(f"   - {asset.asset_code}: {asset.name}")
        print(f"     Category: {asset.category.name}, Status: {asset.status}")
        print(f"     Purchase: ₹{asset.purchase_cost}, Current: ₹{asset.current_value}")
        print(f"     Depreciation: {asset.depreciation_percentage}%")

    # Test depreciation calculation
    print("\n4. Testing Depreciation Calculation:")
    test_asset = assets.first()
    if test_asset:
        print(f"   Asset: {test_asset.asset_code}")
        print(f"   Age: {test_asset.age_years:.2f} years")
        print(f"   Purchase Cost: ₹{test_asset.purchase_cost}")
        print(f"   Current Value: ₹{test_asset.current_value}")
        print(f"   Depreciation: {test_asset.depreciation_percentage}%")
        print(f"   Under Warranty: {'Yes' if test_asset.is_under_warranty else 'No'}")

    # Test Asset Statistics
    print("\n5. Asset Statistics:")
    print(f"   Total Assets: {Asset.objects.count()}")
    print(f"   Active Assets: {Asset.objects.filter(status='in_use').count()}")
    print(f"   Available Assets: {Asset.objects.filter(status='available').count()}")
    print(f"   Assets Under Warranty: {Asset.objects.filter(warranty_expiry__gte=django.utils.timezone.now().date()).count()}")

    print("\n✓ All tests completed successfully!")


if __name__ == '__main__':
    test_inventory_api()
