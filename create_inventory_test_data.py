"""
Create test data for Inventory App
Run with: pipenv run python create_inventory_test_data.py
"""

import django
import os
from datetime import date, timedelta
from decimal import Decimal

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from inventory.models import AssetCategory, AssetLocation, Asset, AssetMaintenance, AssetTransfer
from hr.models import EmployeeProfile
from django.contrib.auth.models import User


def create_test_data():
    print("Creating test data for Inventory App...")

    # Create Asset Categories
    print("\n1. Creating Asset Categories...")
    categories = [
        {
            'name': 'Computers & Laptops',
            'code': 'COMP',
            'category_type': 'electronics',
            'description': 'Desktop computers, laptops, and related equipment',
            'depreciation_rate': Decimal('20.00'),
            'useful_life_years': 5
        },
        {
            'name': 'Furniture',
            'code': 'FURN',
            'category_type': 'furniture',
            'description': 'Desks, chairs, tables, cabinets',
            'depreciation_rate': Decimal('10.00'),
            'useful_life_years': 10
        },
        {
            'name': 'Lab Equipment',
            'code': 'LAB',
            'category_type': 'lab_equipment',
            'description': 'Science lab equipment and apparatus',
            'depreciation_rate': Decimal('15.00'),
            'useful_life_years': 7
        },
        {
            'name': 'Sports Equipment',
            'code': 'SPORT',
            'category_type': 'sports_equipment',
            'description': 'Sports and physical education equipment',
            'depreciation_rate': Decimal('25.00'),
            'useful_life_years': 4
        },
        {
            'name': 'Projectors & AV Equipment',
            'code': 'AV',
            'category_type': 'electronics',
            'description': 'Projectors, speakers, microphones, and AV equipment',
            'depreciation_rate': Decimal('20.00'),
            'useful_life_years': 5
        }
    ]

    created_categories = {}
    for cat_data in categories:
        category, created = AssetCategory.objects.get_or_create(
            code=cat_data['code'],
            defaults=cat_data
        )
        created_categories[cat_data['code']] = category
        print(f"  {'Created' if created else 'Found'}: {category.name}")

    # Create Asset Locations
    print("\n2. Creating Asset Locations...")
    locations = [
        {
            'name': 'Computer Lab 1',
            'building': 'Main Block',
            'room_number': '101',
            'floor': 'First Floor',
            'location_type': 'lab',
            'capacity': 40
        },
        {
            'name': 'Computer Lab 2',
            'building': 'Main Block',
            'room_number': '102',
            'floor': 'First Floor',
            'location_type': 'lab',
            'capacity': 40
        },
        {
            'name': 'Physics Lab',
            'building': 'Science Block',
            'room_number': '201',
            'floor': 'Second Floor',
            'location_type': 'lab',
            'capacity': 30
        },
        {
            'name': 'Chemistry Lab',
            'building': 'Science Block',
            'room_number': '202',
            'floor': 'Second Floor',
            'location_type': 'lab',
            'capacity': 30
        },
        {
            'name': 'Principal Office',
            'building': 'Admin Block',
            'room_number': '001',
            'floor': 'Ground Floor',
            'location_type': 'office'
        },
        {
            'name': 'Library',
            'building': 'Main Block',
            'room_number': '301',
            'floor': 'Third Floor',
            'location_type': 'library',
            'capacity': 100
        },
        {
            'name': 'Sports Room',
            'building': 'Sports Complex',
            'room_number': 'SR-01',
            'floor': 'Ground Floor',
            'location_type': 'sports_room'
        },
        {
            'name': 'Store Room',
            'building': 'Main Block',
            'room_number': 'STORE',
            'floor': 'Ground Floor',
            'location_type': 'store'
        }
    ]

    created_locations = {}
    for loc_data in locations:
        location, created = AssetLocation.objects.get_or_create(
            building=loc_data['building'],
            room_number=loc_data['room_number'],
            defaults=loc_data
        )
        created_locations[loc_data['room_number']] = location
        print(f"  {'Created' if created else 'Found'}: {location.name}")

    # Get first user for created_by field
    try:
        user = User.objects.first()
    except:
        user = None

    # Create Assets
    print("\n3. Creating Assets...")
    assets_data = [
        # Computers
        {
            'name': 'Dell OptiPlex Desktop',
            'category': created_categories['COMP'],
            'asset_code': 'COMP-001',
            'serial_number': 'DELL123456',
            'purchase_date': date(2023, 1, 15),
            'purchase_cost': Decimal('45000.00'),
            'vendor_name': 'Dell India',
            'location': created_locations['101'],
            'status': 'in_use',
            'condition': 'good',
            'warranty_expiry': date(2026, 1, 15)
        },
        {
            'name': 'HP ProBook Laptop',
            'category': created_categories['COMP'],
            'asset_code': 'COMP-002',
            'serial_number': 'HP987654',
            'purchase_date': date(2023, 6, 1),
            'purchase_cost': Decimal('55000.00'),
            'vendor_name': 'HP India',
            'location': created_locations['001'],
            'status': 'in_use',
            'condition': 'excellent',
            'warranty_expiry': date(2026, 6, 1)
        },
        # Furniture
        {
            'name': 'Student Desk',
            'category': created_categories['FURN'],
            'asset_code': 'FURN-001',
            'purchase_date': date(2020, 4, 1),
            'purchase_cost': Decimal('3500.00'),
            'vendor_name': 'Local Furniture Store',
            'location': created_locations['101'],
            'status': 'in_use',
            'condition': 'good'
        },
        {
            'name': 'Teacher Table',
            'category': created_categories['FURN'],
            'asset_code': 'FURN-002',
            'purchase_date': date(2020, 4, 1),
            'purchase_cost': Decimal('8000.00'),
            'vendor_name': 'Local Furniture Store',
            'location': created_locations['101'],
            'status': 'in_use',
            'condition': 'fair'
        },
        # Lab Equipment
        {
            'name': 'Digital Microscope',
            'category': created_categories['LAB'],
            'asset_code': 'LAB-001',
            'serial_number': 'MICRO-2023-01',
            'purchase_date': date(2023, 8, 1),
            'purchase_cost': Decimal('25000.00'),
            'vendor_name': 'Scientific Equipment Co.',
            'location': created_locations['201'],
            'status': 'in_use',
            'condition': 'excellent',
            'warranty_expiry': date(2025, 8, 1)
        },
        {
            'name': 'Bunsen Burner Set',
            'category': created_categories['LAB'],
            'asset_code': 'LAB-002',
            'purchase_date': date(2022, 3, 15),
            'purchase_cost': Decimal('12000.00'),
            'vendor_name': 'Scientific Equipment Co.',
            'location': created_locations['202'],
            'status': 'in_use',
            'condition': 'good'
        },
        # Sports Equipment
        {
            'name': 'Basketball Set (10 balls)',
            'category': created_categories['SPORT'],
            'asset_code': 'SPORT-001',
            'purchase_date': date(2024, 1, 10),
            'purchase_cost': Decimal('15000.00'),
            'vendor_name': 'Sports World',
            'location': created_locations['SR-01'],
            'status': 'in_use',
            'condition': 'excellent'
        },
        {
            'name': 'Cricket Kit',
            'category': created_categories['SPORT'],
            'asset_code': 'SPORT-002',
            'purchase_date': date(2023, 9, 1),
            'purchase_cost': Decimal('20000.00'),
            'vendor_name': 'Sports World',
            'location': created_locations['SR-01'],
            'status': 'in_use',
            'condition': 'good'
        },
        # AV Equipment
        {
            'name': 'Epson Projector',
            'category': created_categories['AV'],
            'asset_code': 'AV-001',
            'serial_number': 'EPSON-2023-XYZ',
            'purchase_date': date(2023, 7, 1),
            'purchase_cost': Decimal('35000.00'),
            'vendor_name': 'Epson India',
            'location': created_locations['101'],
            'status': 'in_use',
            'condition': 'excellent',
            'warranty_expiry': date(2026, 7, 1)
        },
        {
            'name': 'Portable Speaker System',
            'category': created_categories['AV'],
            'asset_code': 'AV-002',
            'serial_number': 'SPEAKER-2024-001',
            'purchase_date': date(2024, 2, 1),
            'purchase_cost': Decimal('18000.00'),
            'vendor_name': 'Audio Systems Ltd',
            'location': created_locations['STORE'],
            'status': 'available',
            'condition': 'new',
            'warranty_expiry': date(2027, 2, 1)
        }
    ]

    created_assets = []
    for asset_data in assets_data:
        asset_data['created_by'] = user
        asset, created = Asset.objects.get_or_create(
            asset_code=asset_data['asset_code'],
            defaults=asset_data
        )
        created_assets.append(asset)
        print(f"  {'Created' if created else 'Found'}: {asset.asset_code} - {asset.name}")

    # Create some maintenance records
    print("\n4. Creating Maintenance Records...")
    if created_assets:
        # Maintenance for computer
        maintenance1, created = AssetMaintenance.objects.get_or_create(
            asset=created_assets[0],
            maintenance_date=date(2024, 3, 15),
            defaults={
                'maintenance_type': 'preventive',
                'description': 'RAM upgrade and OS reinstallation',
                'cost': Decimal('5000.00'),
                'vendor_name': 'Tech Support Services',
                'next_maintenance_date': date(2024, 9, 15)
            }
        )
        print(f"  {'Created' if created else 'Found'}: Maintenance for {created_assets[0].asset_code}")

        # Maintenance for projector
        if len(created_assets) > 8:
            maintenance2, created = AssetMaintenance.objects.get_or_create(
                asset=created_assets[8],
                maintenance_date=date(2024, 1, 10),
                defaults={
                    'maintenance_type': 'cleaning',
                    'description': 'Lens cleaning and filter replacement',
                    'cost': Decimal('1500.00'),
                    'vendor_name': 'Epson Service Center',
                    'next_maintenance_date': date(2024, 7, 10)
                }
            )
            print(f"  {'Created' if created else 'Found'}: Maintenance for {created_assets[8].asset_code}")

    print("\n✓ Test data creation completed successfully!")
    print(f"  - {AssetCategory.objects.count()} categories")
    print(f"  - {AssetLocation.objects.count()} locations")
    print(f"  - {Asset.objects.count()} assets")
    print(f"  - {AssetMaintenance.objects.count()} maintenance records")


if __name__ == '__main__':
    create_test_data()
