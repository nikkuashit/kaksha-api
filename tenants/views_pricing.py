"""Pricing endpoints (platform admin config, quotes, public price list). See tenants/PRICING_ENGINE.md.

    /tenants/pricing/config/                  GET, PATCH, PUT   super_admin
    /tenants/pricing/modules/                 CRUD              super_admin
    /tenants/pricing/notification-tiers/      CRUD              super_admin
    /tenants/pricing/preview/                 POST              super_admin (what-if quote)
    /tenants/pricing/public/                  GET               anyone (active prices only)
    /tenants/my-organization/quote/           GET               the school's own admin
    /tenants/organizations/<id>/quote/        GET               super_admin   (see views.py)
    /tenants/organizations/<id>/subscription-pricing/  GET, PATCH  super_admin (see views.py)
"""
from decimal import Decimal, InvalidOperation

from rest_framework import serializers, status, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import ADMIN_ROLES, IsSuperAdmin, get_role
from .audit import record_audit
from .features import MODULE_KEYS, effective_features
from .models import ModulePrice, NotificationTier, PricingConfig, Subscription
from . import pricing_engine as engine

MAX_PRICE = Decimal('10000')
MAX_ALLOWANCE = Decimal('100000')
MAX_RATE = Decimal('1000')
MAX_STUDENTS = 100000


def _non_negative(attrs, fields, ceiling):
    errors = {}
    for name in fields:
        value = attrs.get(name)
        if value is None:
            continue
        if value < 0:
            errors[name] = 'Cannot be negative.'
        elif value > ceiling:
            errors[name] = f'Cannot be more than {ceiling.normalize():f}.'
    if errors:
        raise serializers.ValidationError(errors)


def _snapshot(obj, fields):
    return {f: str(getattr(obj, f)) for f in fields}


# ------------------------------------------------------------------ serializers

class PricingConfigSerializer(serializers.ModelSerializer):
    updated_by_name = serializers.CharField(source='updated_by.username', read_only=True, default=None)

    class Meta:
        model = PricingConfig
        fields = ['base_price_per_student_month', 'gst_rate', 'gst_cap', 'currency', 'minimum_monthly',
                  'annual_discount_percent', 'rounding', 'billing_enforced', 'updated_by_name', 'updated_at']
        read_only_fields = ['billing_enforced', 'updated_by_name', 'updated_at']

    def validate(self, attrs):
        _non_negative(attrs, ['base_price_per_student_month', 'minimum_monthly'], MAX_PRICE)
        _non_negative(attrs, ['gst_cap'], Decimal('1000000'))
        errors = {}
        rate = attrs.get('gst_rate')
        if rate is not None and not (Decimal(0) <= rate <= Decimal('0.5')):
            errors['gst_rate'] = 'Use a fraction between 0 and 0.5 (0.18 means 18%).'
        pct = attrs.get('annual_discount_percent')
        if pct is not None and not (Decimal(0) <= pct <= Decimal(90)):
            errors['annual_discount_percent'] = 'Use a percentage between 0 and 90.'
        cur = attrs.get('currency')
        if cur is not None and (len(cur) != 3 or not cur.isalpha()):
            errors['currency'] = 'Use a 3-letter currency code such as INR.'
        if errors:
            raise serializers.ValidationError(errors)
        if cur is not None:
            attrs['currency'] = cur.upper()
        return attrs


class ModulePriceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ModulePrice
        fields = ['id', 'feature_key', 'label', 'price_per_student_month', 'is_core', 'sort_order', 'active']
        read_only_fields = ['id']

    def validate_feature_key(self, value):
        if value not in MODULE_KEYS:
            raise serializers.ValidationError('Unknown module. Choose one of: ' + ', '.join(MODULE_KEYS))
        return value

    def validate(self, attrs):
        _non_negative(attrs, ['price_per_student_month'], MAX_PRICE)
        return attrs


TIER_ALLOWANCES = ['whatsapp_included_per_student', 'sms_included_per_student',
                   'voice_minutes_included_per_student']
TIER_RATES = ['whatsapp_overage_rate', 'sms_overage_rate', 'voice_overage_rate_per_minute']
TIER_FIELDS = ['key', 'label', 'price_per_student_month', *TIER_ALLOWANCES, *TIER_RATES,
               'sort_order', 'active']


class NotificationTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationTier
        fields = ['id', *TIER_FIELDS]
        read_only_fields = ['id']

    def validate_key(self, value):
        if self.instance is not None and self.instance.key == 'none' and value != 'none':
            raise serializers.ValidationError("The 'none' tier cannot be renamed.")
        return value

    def validate(self, attrs):
        _non_negative(attrs, ['price_per_student_month'], MAX_PRICE)
        _non_negative(attrs, TIER_ALLOWANCES, MAX_ALLOWANCE)
        _non_negative(attrs, TIER_RATES, MAX_RATE)
        if self.instance is not None and self.instance.key == 'none' and attrs.get('active') is False:
            raise serializers.ValidationError({'active': "The 'none' tier must stay active."})
        return attrs


# ------------------------------------------------------------------ platform admin CRUD

class PricingConfigView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        return Response(PricingConfigSerializer(PricingConfig.get()).data)

    def _save(self, request, partial):
        cfg = PricingConfig.get()
        before = _snapshot(cfg, ['base_price_per_student_month', 'gst_rate', 'gst_cap', 'currency',
                                 'minimum_monthly', 'annual_discount_percent', 'rounding'])
        ser = PricingConfigSerializer(cfg, data=request.data, partial=partial)
        ser.is_valid(raise_exception=True)
        cfg = ser.save(updated_by=request.user)
        after = _snapshot(cfg, list(before))
        record_audit(request, None, 'update', cfg, before=before, after=after)
        return Response(PricingConfigSerializer(cfg).data)

    def patch(self, request):
        return self._save(request, True)

    def put(self, request):
        return self._save(request, False)


class _PricingCrudViewSet(viewsets.ModelViewSet):
    permission_classes = [IsSuperAdmin]
    pagination_class = None
    snapshot_fields = []

    def perform_create(self, serializer):
        obj = serializer.save()
        record_audit(self.request, None, 'create', obj, after=_snapshot(obj, self.snapshot_fields))

    def perform_update(self, serializer):
        before = _snapshot(serializer.instance, self.snapshot_fields)
        obj = serializer.save()
        record_audit(self.request, None, 'update', obj, before=before,
                     after=_snapshot(obj, self.snapshot_fields))

    def perform_destroy(self, instance):
        before = _snapshot(instance, self.snapshot_fields)
        label = str(instance)
        model_label = instance._meta.label
        pk = instance.pk
        instance.delete()
        record_audit(self.request, None, 'delete', (model_label, pk, label), before=before)


class ModulePriceViewSet(_PricingCrudViewSet):
    queryset = ModulePrice.objects.all()
    serializer_class = ModulePriceSerializer
    snapshot_fields = ['feature_key', 'label', 'price_per_student_month', 'is_core', 'active']


class NotificationTierViewSet(_PricingCrudViewSet):
    queryset = NotificationTier.objects.all()
    serializer_class = NotificationTierSerializer
    snapshot_fields = TIER_FIELDS

    def destroy(self, request, *args, **kwargs):
        tier = self.get_object()
        if tier.key == 'none':
            return Response({'detail': "The 'none' tier cannot be deleted."}, status=status.HTTP_400_BAD_REQUEST)
        if tier.subscriptions.exists():
            return Response({'detail': 'Schools are on this tier. Deactivate it instead of deleting.'},
                            status=status.HTTP_409_CONFLICT)
        return super().destroy(request, *args, **kwargs)


# ------------------------------------------------------------------ quotes

def parse_period(request):
    """(period, error Response). Missing -> the current month."""
    period = request.query_params.get('period') or engine.current_period()
    if not engine.valid_period(period):
        return None, Response({'period': ['Use YYYY-MM, for example 2026-12.']}, status=400)
    return period, None


def _decimal_or_none(value, name, ceiling=MAX_PRICE):
    if value is None or value == '':
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise serializers.ValidationError({name: ['Enter a number.']})
    if not d.is_finite() or d < 0 or d > ceiling:
        raise serializers.ValidationError({name: [f'Enter a number from 0 to {ceiling}.']})
    return d


def quote_payload(organization, period, annual=False):
    """The quote plus what a school/platform admin needs to read it: plan, tier, modules."""
    q = engine.quote(organization, period, annual)
    sub = Subscription.objects.filter(organization=organization).select_related(
        'plan', 'notification_tier').first()
    flags = effective_features(organization, sub)
    modules = [{'feature_key': m.feature_key, 'label': m.label,
                'price_per_student_month': m.price_per_student_month, 'is_core': m.is_core,
                'enabled': bool(flags.get(m.feature_key))}
               for m in ModulePrice.objects.filter(active=True)]
    tier = sub.notification_tier if sub else None
    return {
        **q,
        'organization': {'id': str(organization.id), 'name': organization.name, 'slug': organization.slug},
        'plan': {
            'name': sub.plan.name if sub else None,
            'status': sub.status if sub else None,
            'notification_tier': {'key': tier.key, 'label': tier.label} if tier else None,
            'custom_price_per_student': sub.custom_price_per_student if sub else None,
        },
        'features': flags,
        'modules': modules,
    }


class PreviewView(APIView):
    """POST: a what-if quote from the saved prices, for the platform admin's calculator."""
    permission_classes = [IsSuperAdmin]

    def post(self, request):
        data = request.data
        try:
            students = int(data.get('students', 0))
        except (TypeError, ValueError):
            return Response({'students': ['Enter a whole number.']}, status=400)
        if not 0 <= students <= MAX_STUDENTS:
            return Response({'students': [f'Enter 0 to {MAX_STUDENTS}.']}, status=400)
        modules = data.get('modules')
        if modules is not None and not isinstance(modules, list):
            return Response({'modules': ['Send a list of module keys.']}, status=400)
        usage_in = data.get('usage') or {}
        usage = {}
        for ch in (*engine.METERED_CHANNELS, *engine.FREE_CHANNELS):
            try:
                n = int(usage_in.get(ch, 0))
            except (TypeError, ValueError):
                return Response({'usage': [f'{ch} must be a whole number.']}, status=400)
            if n < 0:
                return Response({'usage': [f'{ch} cannot be negative.']}, status=400)
            usage[ch] = n
        period, err = parse_period(request)
        if err:
            return err
        try:
            custom = _decimal_or_none(data.get('custom_price_per_student'), 'custom_price_per_student')
        except serializers.ValidationError as exc:
            return Response(exc.detail, status=400)
        tier_key = data.get('tier') or None
        if tier_key and not NotificationTier.objects.filter(key=tier_key).exists():
            return Response({'tier': ['Unknown tier.']}, status=400)
        q = engine.quote_inputs(student_count=students, module_keys=modules, tier_key=tier_key,
                                custom_price_per_student=custom, usage=usage,
                                annual=bool(data.get('annual')), period=period)
        return Response(q)


class PublicPricingView(APIView):
    """Active prices for the signup page. No internal fields. Optional `?students=&tier=&modules=a,b&annual=1`
    adds a `quote` for those inputs (all priced modules when `modules` is omitted)."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        cfg = PricingConfig.get()
        modules = ModulePrice.objects.filter(active=True, is_core=False)
        tiers = NotificationTier.objects.filter(active=True)
        data = {
            'currency': cfg.currency,
            'base_price_per_student_month': cfg.base_price_per_student_month,
            'gst_rate': cfg.gst_rate,
            'gst_cap': cfg.gst_cap,
            'minimum_monthly': cfg.minimum_monthly,
            'annual_discount_percent': cfg.annual_discount_percent,
            'billing_active': cfg.billing_enforced,
            'modules': [{'feature_key': m.feature_key, 'label': m.label,
                         'price_per_student_month': m.price_per_student_month} for m in modules],
            'tiers': [{k: getattr(t, k) for k in TIER_FIELDS
                       if k not in ('sort_order', 'active')} for t in tiers],
        }
        raw = request.query_params.get('students')
        if raw not in (None, ''):
            try:
                students = int(raw)
            except ValueError:
                return Response({'students': ['Enter a whole number.']}, status=400)
            if not 0 <= students <= MAX_STUDENTS:
                return Response({'students': [f'Enter 0 to {MAX_STUDENTS}.']}, status=400)
            tier_key = request.query_params.get('tier') or None
            if tier_key and not tiers.filter(key=tier_key).exists():
                return Response({'tier': ['Unknown tier.']}, status=400)
            mods = request.query_params.get('modules')
            keys = None if mods is None else [k for k in mods.split(',') if k]
            quote = engine.quote_inputs(
                student_count=students, module_keys=keys, tier_key=tier_key,
                annual=request.query_params.get('annual') in ('1', 'true'))
            # Never leak usage or note internals on the public page.
            quote.pop('usage', None)
            data['quote'] = quote
        return Response(data)


class MyQuoteView(APIView):
    """GET /tenants/my-organization/quote/?period=YYYY-MM - the school admin's own itemised quote."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import resolve_own_organization
        organization, error = resolve_own_organization(request)
        if error is not None:
            return error
        if get_role(request.user) not in ADMIN_ROLES:
            return Response({'detail': 'Only school administrators can view the plan and charges.'}, status=403)
        period, err = parse_period(request)
        if err:
            return err
        return Response(quote_payload(organization, period, request.query_params.get('cycle') == 'annual'))
