"""
Inventory App - Asset and Equipment Management

Manages school assets including computers, furniture, lab equipment, sports equipment.
Includes:
- Asset categorization and tagging
- Asset assignment to locations (rooms, labs, offices)
- Asset condition tracking and maintenance history
- Depreciation tracking
- Asset disposal workflow
"""

import uuid
from decimal import Decimal
from datetime import date
from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from hr.models import EmployeeProfile
from tenants.models import TenantScopedModel


class AssetCategory(TenantScopedModel):
    """
    Asset categories for organizing inventory.
    Examples: Computers, Furniture, Lab Equipment, Sports Equipment, Books, etc.
    """
    CATEGORY_TYPES = [
        ('electronics', 'Electronics'),
        ('furniture', 'Furniture'),
        ('lab_equipment', 'Lab Equipment'),
        ('sports_equipment', 'Sports Equipment'),
        ('books', 'Books & Library'),
        ('vehicles', 'Vehicles'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, help_text="Short code e.g., COMP, FURN, LAB")
    category_type = models.CharField(max_length=20, choices=CATEGORY_TYPES, default='other')
    description = models.TextField(blank=True)

    # Depreciation settings
    depreciation_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('10.00'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        help_text="Annual depreciation rate as percentage (e.g., 10.00 for 10%)"
    )
    useful_life_years = models.PositiveIntegerField(
        default=5,
        help_text="Expected useful life in years"
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Asset Categories'
        unique_together = [('organization', 'name'), ('organization', 'code')]

    def __str__(self):
        return f"{self.name} ({self.code})"


class AssetLocation(TenantScopedModel):
    """
    Physical locations where assets can be assigned.
    Examples: Classrooms, Labs, Offices, Store Rooms, etc.
    """
    LOCATION_TYPES = [
        ('classroom', 'Classroom'),
        ('lab', 'Laboratory'),
        ('office', 'Office'),
        ('library', 'Library'),
        ('sports_room', 'Sports Room'),
        ('store', 'Store Room'),
        ('auditorium', 'Auditorium'),
        ('playground', 'Playground'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    building = models.CharField(max_length=100, blank=True, help_text="Building name or block")
    room_number = models.CharField(max_length=50, blank=True)
    floor = models.CharField(max_length=20, blank=True)
    location_type = models.CharField(max_length=20, choices=LOCATION_TYPES, default='other')

    # Capacity and details
    capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum capacity (e.g., number of students)"
    )
    area_sqft = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Area in square feet"
    )

    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['building', 'room_number', 'name']
        unique_together = ['organization', 'building', 'room_number']

    def __str__(self):
        if self.building and self.room_number:
            return f"{self.name} - {self.building}, Room {self.room_number}"
        return self.name

    @property
    def full_location(self):
        """Return full location string."""
        parts = [self.name]
        if self.building:
            parts.append(self.building)
        if self.room_number:
            parts.append(f"Room {self.room_number}")
        return ", ".join(parts)


class Asset(TenantScopedModel):
    """
    Individual asset/equipment tracking.
    Tracks purchase, depreciation, condition, location, and assignment.
    """
    CONDITION_CHOICES = [
        ('new', 'New'),
        ('excellent', 'Excellent'),
        ('good', 'Good'),
        ('fair', 'Fair'),
        ('poor', 'Poor'),
        ('under_repair', 'Under Repair'),
        ('disposed', 'Disposed'),
    ]

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('in_use', 'In Use'),
        ('available', 'Available'),
        ('under_maintenance', 'Under Maintenance'),
        ('retired', 'Retired'),
        ('disposed', 'Disposed'),
        ('lost', 'Lost/Stolen'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Basic Information
    name = models.CharField(max_length=200, help_text="Asset name or description")
    category = models.ForeignKey(
        AssetCategory,
        on_delete=models.PROTECT,
        related_name='assets'
    )

    # Identification
    asset_code = models.CharField(
        max_length=50,
        help_text="Unique asset code/tag (e.g., COMP-001)"
    )
    serial_number = models.CharField(
        max_length=100,
        blank=True,
        help_text="Manufacturer serial number"
    )
    barcode = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Barcode for scanning"
    )

    # Purchase Information
    purchase_date = models.DateField()
    purchase_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))]
    )
    vendor_name = models.CharField(max_length=200, blank=True)
    invoice_number = models.CharField(max_length=100, blank=True)

    # Depreciation & Value
    current_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0'))],
        help_text="Current depreciated value (auto-calculated)"
    )
    salvage_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0'),
        validators=[MinValueValidator(Decimal('0'))],
        help_text="Residual value at end of useful life"
    )

    # Condition & Status
    condition = models.CharField(max_length=20, choices=CONDITION_CHOICES, default='new')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')

    # Location & Assignment
    location = models.ForeignKey(
        AssetLocation,
        on_delete=models.PROTECT,
        related_name='assets',
        null=True,
        blank=True
    )
    assigned_to = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_assets',
        help_text="Employee responsible for this asset"
    )

    # Warranty & Insurance
    warranty_expiry = models.DateField(
        null=True,
        blank=True,
        help_text="Warranty expiration date"
    )
    insurance_policy_number = models.CharField(max_length=100, blank=True)
    insurance_expiry = models.DateField(null=True, blank=True)

    # Additional Information
    manufacturer = models.CharField(max_length=200, blank=True)
    model_number = models.CharField(max_length=100, blank=True)
    specifications = models.TextField(blank=True, help_text="Technical specifications")
    notes = models.TextField(blank=True)

    # Media
    photo = models.ImageField(
        upload_to='inventory/assets/%Y/%m/',
        null=True,
        blank=True,
        help_text="Asset photo"
    )

    # Disposal Information
    disposal_date = models.DateField(null=True, blank=True)
    disposal_method = models.CharField(
        max_length=100,
        blank=True,
        help_text="Method of disposal (sold, scrapped, donated, etc.)"
    )
    disposal_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Value recovered from disposal"
    )
    disposal_notes = models.TextField(blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='+',
        help_text="User who added this asset"
    )

    class Meta:
        ordering = ['asset_code']
        unique_together = [('organization', 'asset_code'), ('organization', 'barcode')]
        indexes = [
            models.Index(fields=['category']),
            models.Index(fields=['location']),
            models.Index(fields=['assigned_to']),
            models.Index(fields=['status']),
            models.Index(fields=['condition']),
        ]

    def __str__(self):
        return f"{self.asset_code} - {self.name}"

    @property
    def is_under_warranty(self):
        """Check if asset is still under warranty."""
        if not self.warranty_expiry:
            return False
        return self.warranty_expiry >= date.today()

    @property
    def age_years(self):
        """Calculate asset age in years."""
        if not self.purchase_date:
            return 0
        age_days = (date.today() - self.purchase_date).days
        return age_days / 365.25

    @property
    def depreciation_percentage(self):
        """Calculate total depreciation percentage."""
        if self.purchase_cost == 0:
            return Decimal('0')
        depreciated = self.purchase_cost - self.current_value
        return (depreciated / self.purchase_cost * 100).quantize(Decimal('0.01'))

    def calculate_depreciation(self):
        """
        Calculate current value based on straight-line depreciation.
        Formula: Current Value = Purchase Cost - (Annual Depreciation × Years)
        Annual Depreciation = (Purchase Cost - Salvage Value) / Useful Life
        """
        if not self.purchase_date or not self.category:
            return self.purchase_cost

        age_years = self.age_years
        useful_life = self.category.useful_life_years

        # If asset age exceeds useful life, return salvage value
        if age_years >= useful_life:
            return self.salvage_value

        # Calculate annual depreciation
        depreciable_amount = self.purchase_cost - self.salvage_value
        annual_depreciation = depreciable_amount / Decimal(str(useful_life))

        # Calculate current value
        total_depreciation = annual_depreciation * Decimal(str(age_years))
        current_value = self.purchase_cost - total_depreciation

        # Ensure current value doesn't go below salvage value
        return max(current_value, self.salvage_value).quantize(Decimal('0.01'))

    def update_depreciation(self):
        """Update current_value based on depreciation calculation."""
        self.current_value = self.calculate_depreciation()
        self.save(update_fields=['current_value', 'updated_at'])

    def clean(self):
        """Validate asset data."""
        if self.disposal_date and self.disposal_date < self.purchase_date:
            raise ValidationError("Disposal date cannot be before purchase date.")

        if self.warranty_expiry and self.warranty_expiry < self.purchase_date:
            raise ValidationError("Warranty expiry cannot be before purchase date.")

        if self.salvage_value > self.purchase_cost:
            raise ValidationError("Salvage value cannot exceed purchase cost.")

    def save(self, *args, **kwargs):
        """Auto-calculate current value before saving."""
        if not self.current_value or self.current_value == 0:
            self.current_value = self.calculate_depreciation()
        super().save(*args, **kwargs)


class AssetMaintenance(models.Model):
    """
    Maintenance and repair records for assets.
    Tracks scheduled maintenance, repairs, and service history.
    """
    MAINTENANCE_TYPES = [
        ('preventive', 'Preventive Maintenance'),
        ('repair', 'Repair'),
        ('inspection', 'Inspection'),
        ('calibration', 'Calibration'),
        ('cleaning', 'Cleaning'),
        ('upgrade', 'Upgrade'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name='maintenance_records'
    )

    maintenance_type = models.CharField(max_length=20, choices=MAINTENANCE_TYPES, default='repair')
    maintenance_date = models.DateField()
    description = models.TextField(help_text="Description of maintenance work performed")

    # Cost details
    cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0'),
        validators=[MinValueValidator(Decimal('0'))]
    )
    vendor_name = models.CharField(max_length=200, blank=True)
    invoice_number = models.CharField(max_length=100, blank=True)

    # Performance details
    performed_by = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='maintenance_performed',
        help_text="Internal employee or external technician name in notes"
    )

    # Next scheduled maintenance
    next_maintenance_date = models.DateField(
        null=True,
        blank=True,
        help_text="Next scheduled maintenance date"
    )

    # Documentation
    document = models.FileField(
        upload_to='inventory/maintenance/%Y/%m/',
        null=True,
        blank=True,
        help_text="Invoice, report, or documentation"
    )

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-maintenance_date']
        indexes = [
            models.Index(fields=['asset', 'maintenance_date']),
            models.Index(fields=['next_maintenance_date']),
        ]
        verbose_name = 'Asset Maintenance'
        verbose_name_plural = 'Asset Maintenance Records'

    def __str__(self):
        return f"{self.asset.asset_code} - {self.maintenance_type} on {self.maintenance_date}"

    @property
    def is_scheduled_maintenance_due(self):
        """Check if next scheduled maintenance is due."""
        if not self.next_maintenance_date:
            return False
        return self.next_maintenance_date <= date.today()


class AssetTransfer(models.Model):
    """
    Asset transfer records tracking movement between locations.
    Maintains audit trail of asset movements.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('in_transit', 'In Transit'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name='transfers'
    )

    # Transfer details
    from_location = models.ForeignKey(
        AssetLocation,
        on_delete=models.PROTECT,
        related_name='transfers_from',
        null=True,
        blank=True
    )
    to_location = models.ForeignKey(
        AssetLocation,
        on_delete=models.PROTECT,
        related_name='transfers_to'
    )

    from_employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assets_transferred_from',
        help_text="Previous custodian"
    )
    to_employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assets_transferred_to',
        help_text="New custodian"
    )

    # Transfer metadata
    transfer_date = models.DateField()
    reason = models.TextField(help_text="Reason for transfer")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')

    # Approval
    approved_by = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='asset_transfers_approved'
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Completion
    completed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+'
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    notes = models.TextField(blank=True)

    # Audit
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='+'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-transfer_date', '-created_at']
        indexes = [
            models.Index(fields=['asset', 'transfer_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        from_loc = self.from_location.name if self.from_location else "Unassigned"
        to_loc = self.to_location.name
        return f"{self.asset.asset_code}: {from_loc} → {to_loc}"

    def clean(self):
        """Validate transfer data."""
        if self.from_location == self.to_location:
            raise ValidationError("Transfer destination must be different from source location.")

    def complete_transfer(self, user=None):
        """Complete the transfer and update asset location/assignment."""
        from django.utils import timezone

        if self.status == 'completed':
            raise ValidationError("Transfer is already completed.")
        if self.status != 'in_transit':
            raise ValidationError("Only approved (in-transit) transfers can be completed.")

        # Update asset
        self.asset.location = self.to_location
        if self.to_employee:
            self.asset.assigned_to = self.to_employee
        self.asset.save()

        # Update transfer status
        self.status = 'completed'
        self.completed_at = timezone.now()
        self.completed_by = user
        self.save()
