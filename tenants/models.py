"""
Tenants App - Multi-tenant Organization Management

This module handles:
- Organization (root tenant entity)
- School (1:1 with Organization)
- Subscription management
- Billing and invoices
- Audit logging
"""

import uuid
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator

from .context import get_current_organization_id


# ==============================================================================
# BASE MODELS
# ==============================================================================

class TimeStampedModel(models.Model):
    """Abstract base model with timestamp fields"""
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantScopedManager(models.Manager):
    """
    Automatically filters by the current request's organization (set by
    TenantMiddleware via a context var). If no organization context is
    set (e.g. a management command, migration, or a request that
    couldn't resolve a tenant), returns the FULL unfiltered queryset -
    callers that need cross-tenant access outside of a request (seed
    scripts, Django admin under IsSameTenant-exempt routes) get it by
    default; actual API endpoints are still protected by the
    `IsSameTenant` permission class, which fails closed when no tenant
    could be resolved.
    """

    def get_queryset(self):
        qs = super().get_queryset()
        organization_id = get_current_organization_id()
        if organization_id is not None:
            qs = qs.filter(organization_id=organization_id)
        return qs


class TenantScopedModel(models.Model):
    """
    Abstract base for models that belong to a single Organization.
    `organization` is nullable at the model level to keep migrations safe
    (existing rows get backfilled via a data migration before any
    NOT NULL constraint is added per-app); application code should treat
    it as required going forward.
    """
    organization = models.ForeignKey(
        'tenants.Organization',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='%(app_label)s_%(class)s_set',
    )

    objects = TenantScopedManager()
    all_objects = models.Manager()  # unfiltered escape hatch

    class Meta:
        abstract = True


# ==============================================================================
# SUBSCRIPTION MANAGEMENT
# ==============================================================================

class SubscriptionPlan(TimeStampedModel):
    """SaaS subscription plans"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    billing_period = models.CharField(
        max_length=20,
        choices=[
            ('monthly', 'Monthly'),
            ('quarterly', 'Quarterly'),
            ('yearly', 'Yearly')
        ],
        default='monthly'
    )

    # Feature limits
    max_students = models.IntegerField(null=True, blank=True)
    max_staff = models.IntegerField(null=True, blank=True)
    max_storage_gb = models.IntegerField(null=True, blank=True)
    features = models.JSONField(default=dict)

    is_active = models.BooleanField(default=True)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'price']
        indexes = [
            models.Index(fields=['is_active', 'display_order']),
        ]

    def __str__(self):
        return f"{self.name} - ${self.price}/{self.billing_period}"


class SchoolGroup(TimeStampedModel):
    """
    An OWNER layer above schools (a chain / trust). Each school is still its own
    tenant (Organization); a group only links several of them so the owner can
    see roll-ups and act inside member schools. See tenants/GROUPS.md.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


def default_weekend_days():
    return [6]  # Sunday only: what every school had before this was configurable


class Organization(TimeStampedModel):
    """Root tenant entity representing a school organization"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    group = models.ForeignKey(
        'tenants.SchoolGroup', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='organizations',
        help_text='Optional owner group (chain) this school belongs to. At most one.',
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    domain = models.CharField(max_length=255, unique=True, null=True, blank=True)

    # Contact Information
    email = models.EmailField()
    phone = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, default='India')
    postal_code = models.CharField(max_length=20, blank=True)

    # Locale: what dates, money, weekends and messages look like for this school (see kaksha/country_packs.py for the
    # per-country defaults). Served to every client through /tenants/branding/ so nothing needs to hard-code a country.
    country_code = models.CharField(max_length=2, default='IN', help_text='ISO 3166-1 alpha-2')
    timezone = models.CharField(max_length=64, default='Asia/Kolkata', help_text='IANA time zone')
    default_language = models.CharField(max_length=10, default='en', help_text='Default UI/message language')
    currency = models.CharField(max_length=3, default='INR', help_text='ISO 4217')
    weekend_days = models.JSONField(default=default_weekend_days, blank=True, help_text='Python weekdays (Mon=0..Sun=6) with no school')

    # Status
    is_active = models.BooleanField(default=True)
    is_verified = models.BooleanField(default=False)

    # Metadata
    settings = models.JSONField(default=dict)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['slug']),
            models.Index(fields=['domain']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        return self.name


class GroupMembership(TimeStampedModel):
    """A group_admin user's role in a SchoolGroup: owner (acts as school_admin in every
    member school) or viewer (read-only, no clinical/pastoral data)."""
    OWNER = 'owner'
    VIEWER = 'viewer'
    ROLE_CHOICES = [(OWNER, 'Owner'), (VIEWER, 'Viewer')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        'auth.User', on_delete=models.CASCADE, related_name='group_memberships')
    group = models.ForeignKey(SchoolGroup, on_delete=models.CASCADE, related_name='memberships')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=VIEWER)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['group__name', 'user__username']
        constraints = [
            models.UniqueConstraint(fields=['user', 'group'], name='uniq_group_membership'),
        ]

    def __str__(self):
        return f"{self.user} - {self.role} of {self.group}"


# ==============================================================================
# DYNAMIC PRICING (see tenants/PRICING_ENGINE.md)
# ==============================================================================

class PricingConfig(models.Model):
    """Platform-wide pricing knobs. A SINGLETON (pk is always 1): use `PricingConfig.get()`."""
    ROUND_NONE = 'none'
    ROUND_NEAREST = 'nearest_rupee'
    ROUND_UP = 'up_rupee'
    ROUNDING_CHOICES = [
        (ROUND_NONE, 'Exact to the paisa'),
        (ROUND_NEAREST, 'Total to the nearest rupee'),
        (ROUND_UP, 'Total rounded up to the next rupee'),
    ]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    base_price_per_student_month = models.DecimalField(max_digits=10, decimal_places=2, default=10)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=4, default='0.18')
    # Ceiling on the GST of one school's monthly quote; null = no ceiling.
    gst_cap = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=50)
    currency = models.CharField(max_length=3, default='INR')
    minimum_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    annual_discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    rounding = models.CharField(max_length=20, choices=ROUNDING_CHOICES, default=ROUND_NONE)
    # While False every number is calculated and shown, but `amount_payable` stays 0.
    # Deliberately NOT editable through the API: flipping it is a deliberate ops step.
    billing_enforced = models.BooleanField(default=False)
    updated_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.id = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return 'Pricing configuration'


class ModulePrice(TimeStampedModel):
    """Per-student monthly price of an add-on module (a key of tenants.features.MODULE_KEYS).
    `is_core` modules are always included and never add to the quote."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    feature_key = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=100)
    price_per_student_month = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_core = models.BooleanField(default=False)
    sort_order = models.IntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'feature_key']

    def __str__(self):
        return f'{self.label} ({self.price_per_student_month}/student/month)'


class NotificationTier(TimeStampedModel):
    """A notification add-on level. In-app and push messages are unlimited in every tier;
    WhatsApp, SMS and voice have a monthly allowance per student and an overage rate."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.SlugField(max_length=40, unique=True)
    label = models.CharField(max_length=100)
    price_per_student_month = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    whatsapp_included_per_student = models.DecimalField(max_digits=8, decimal_places=3, default=0)
    sms_included_per_student = models.DecimalField(max_digits=8, decimal_places=3, default=0)
    voice_minutes_included_per_student = models.DecimalField(max_digits=8, decimal_places=3, default=0)
    whatsapp_overage_rate = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    sms_overage_rate = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    voice_overage_rate_per_minute = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    sort_order = models.IntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'key']

    def __str__(self):
        return self.label


class Subscription(TimeStampedModel):
    """Organization subscription management"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(
        Organization,
        on_delete=models.CASCADE,
        related_name='subscription'
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions'
    )

    status = models.CharField(
        max_length=20,
        choices=[
            ('trial', 'Trial'),
            ('active', 'Active'),
            ('suspended', 'Suspended'),
            ('cancelled', 'Cancelled'),
            ('expired', 'Expired')
        ],
        default='trial'
    )

    trial_start_date = models.DateField(null=True, blank=True)
    trial_end_date = models.DateField(null=True, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    auto_renew = models.BooleanField(default=True)

    # Per-school add-on switches layered over the (shared) plan's `features`:
    # {feature_key: bool}. A key present here wins over the plan.
    feature_overrides = models.JSONField(default=dict, blank=True)

    # Pricing (tenants/pricing_engine.py): null tier = the 'none' tier (no notification add-on);
    # custom_price_per_student, when set by a platform admin, replaces base + module + tier fees.
    notification_tier = models.ForeignKey(
        NotificationTier, null=True, blank=True, on_delete=models.PROTECT, related_name='subscriptions')
    custom_price_per_student = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    # Usage tracking
    current_students = models.IntegerField(default=0)
    current_staff = models.IntegerField(default=0)
    current_storage_gb = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ['-start_date']
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['end_date']),
        ]

    def __str__(self):
        return f"{self.organization.name} - {self.plan.name} ({self.status})"


class School(TimeStampedModel):
    """School entity - 1:1 with Organization"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(
        Organization,
        on_delete=models.CASCADE,
        related_name='school'
    )

    # Basic Information
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=100, blank=True)
    tagline = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    established_year = models.IntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1800), MaxValueValidator(2100)]
    )

    # Contact
    email = models.EmailField()
    phone = models.CharField(max_length=20)
    website = models.URLField(blank=True)

    # Address
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    country = models.CharField(max_length=100, default='India')
    postal_code = models.CharField(max_length=20)

    # Media
    logo = models.ImageField(upload_to='schools/logos/', null=True, blank=True)
    banner_image = models.ImageField(upload_to='schools/banners/', null=True, blank=True)

    # Settings
    timezone = models.CharField(max_length=50, default='Asia/Kolkata')
    language = models.CharField(max_length=10, default='en')
    currency = models.CharField(max_length=10, default='INR')
    config = models.JSONField(default=dict)

    # Status
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
            models.Index(fields=['slug']),
        ]

    def __str__(self):
        return self.name


# ==============================================================================
# IDENTITY ASSETS (logo / cover / signing authorities) - see tenants/IDENTITY_ASSETS.md
# ==============================================================================

class OrganizationBranding(models.Model):
    """Per-school identity extras. The LOGO lives in academics.SchoolSettings.logo (the field
    every PDF already reads); this row adds the login-page COVER image and change timestamps."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE, related_name='branding')
    # 'branding/' is a PUBLIC media prefix: the cover appears on the pre-login page.
    cover = models.ImageField(upload_to='branding/cover/', null=True, blank=True)
    logo_updated_at = models.DateTimeField(null=True, blank=True)
    cover_updated_at = models.DateTimeField(null=True, blank=True)
    # School theme colour '#RRGGBB' (lowercase); null = default brand navy. Validated by kaksha.theme_color.
    theme_color = models.CharField(max_length=7, null=True, blank=True)
    updated_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Branding of {self.organization_id}'


def _authority_signature_upload(instance, filename):
    from kaksha.private_files import private_upload_path
    return private_upload_path('signatures')(instance, filename)


class SchoolAuthority(TenantScopedModel):
    """A person who signs school documents (principal, ...). The signature image is PRIVATE
    storage (never under a public media prefix) and only reachable via signed, short-lived URLs."""
    USE_REPORT_CARD = 'report_card'
    USE_CERTIFICATE = 'certificate'
    USE_RECEIPT = 'receipt'
    USE_ID_CARD = 'id_card'
    USE_CHOICES = (USE_REPORT_CARD, USE_CERTIFICATE, USE_RECEIPT, USE_ID_CARD)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    designation = models.CharField(max_length=120, blank=True)
    signature = models.ImageField(upload_to=_authority_signature_upload, null=True, blank=True, max_length=255)
    signed_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    signed_at = models.DateTimeField(null=True, blank=True)
    consent_confirmed_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    uses = models.JSONField(default=list, blank=True)
    # The uses for which this authority is THE default. At most one authority per
    # (organization, use) has a use in its default_uses; `is_default` is derived.
    default_uses = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_active', 'created_at']
        indexes = [models.Index(fields=['organization', 'is_active'])]

    @property
    def is_default(self):
        return bool(self.default_uses)

    @property
    def has_signature(self):
        return bool(self.signature)

    def __str__(self):
        return f'{self.name} ({self.designation})' if self.designation else self.name


# ==============================================================================
# BILLING
# ==============================================================================

class Invoice(TimeStampedModel):
    """Billing invoices"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.CASCADE,
        related_name='invoices'
    )

    invoice_number = models.CharField(max_length=50, unique=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)

    status = models.CharField(
        max_length=20,
        choices=[
            ('draft', 'Draft'),
            ('pending', 'Pending'),
            ('paid', 'Paid'),
            ('overdue', 'Overdue'),
            ('cancelled', 'Cancelled')
        ],
        default='pending'
    )

    invoice_date = models.DateField()
    due_date = models.DateField()
    paid_date = models.DateField(null=True, blank=True)

    # What was billed, frozen when the invoice was made (later price changes never alter an issued invoice).
    period = models.CharField(max_length=7, blank=True, help_text="'YYYY-MM' the invoice covers")
    lines = models.JSONField(default=list, blank=True)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=4, default=0)

    payment_method = models.CharField(max_length=50, blank=True)
    transaction_id = models.CharField(max_length=100, blank=True)

    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-invoice_date']
        indexes = [
            models.Index(fields=['subscription', 'status']),
            models.Index(fields=['invoice_date']),
        ]

    def __str__(self):
        return f"{self.invoice_number} - {self.subscription.organization.name}"


# ==============================================================================
# AUDIT LOGGING
# ==============================================================================

class AppendOnlyViolation(Exception):
    """Raised when code tries to change or delete an audit row."""


class AuditLogQuerySet(models.QuerySet):
    def update(self, *args, **kwargs):
        raise AppendOnlyViolation("Audit log rows cannot be updated.")

    def bulk_update(self, *args, **kwargs):
        raise AppendOnlyViolation("Audit log rows cannot be updated.")

    def delete(self, _allow_purge=False):
        if not _allow_purge:
            raise AppendOnlyViolation("Audit log rows cannot be deleted (retention command only).")
        return super().delete()


class AuditLog(TimeStampedModel):
    """System audit trail. APPEND-ONLY: rows are never updated; deleted only by the
    retention command (purge_audit_log) which passes `_allow_purge=True`.

    model_name = model label ("academics.Student"); object_id / object_repr identify the
    row; changes = {"before": {...}, "after": {...}, "extra": {...}} with only changed
    fields. Sign-in events use actions login, login_failed, logout, password_change."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='audit_logs',
        null=True, blank=True,  # failed logins for an unknown school/user
    )
    user = models.ForeignKey(
        'accounts.UserProfile',
        on_delete=models.SET_NULL,
        null=True,
        related_name='audit_logs'
    )

    action = models.CharField(max_length=50)
    model_name = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    object_repr = models.CharField(max_length=255, blank=True)

    changes = models.JSONField(default=dict)

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    request_id = models.CharField(max_length=64, blank=True)

    objects = AuditLogQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'created_at']),
            models.Index(fields=['user', 'created_at']),
            models.Index(fields=['model_name', 'object_id']),
            models.Index(fields=['action', 'created_at']),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AppendOnlyViolation("Audit log rows cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, _allow_purge=False, **kwargs):
        if not _allow_purge:
            raise AppendOnlyViolation("Audit log rows cannot be deleted (retention command only).")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.action} - {self.model_name} by {self.user}"



class SignupVerification(models.Model):
    """One one-time code sent to verify an email address or a mobile number BEFORE a school account is created.

    One row per send (so the rows themselves are the record every abuse limit counts). The code is never stored,
    only an HMAC of it. A row is dead once it expires, runs out of attempts, is verified, or is consumed by a
    sign-up. Sign-up needs a signed token proving a verified, unconsumed row for the same target.
    """
    CHANNELS = [('email', 'Email'), ('phone', 'Phone')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    channel = models.CharField(max_length=5, choices=CHANNELS)
    target = models.CharField(max_length=254, help_text="Lower-cased email, or the mobile as 91XXXXXXXXXX")
    code_hash = models.CharField(max_length=64)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['channel', 'target', 'created_at']),
            models.Index(fields=['ip_address', 'created_at']),
        ]

    def __str__(self):
        return f'{self.channel} code for {self.target[:3]}***'
