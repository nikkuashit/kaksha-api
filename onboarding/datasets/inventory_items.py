"""Inventory items = fixed assets (``inventory.Asset``). Natural key: asset code / tag.

The inventory module only knows individually tagged assets (one row = one physical item with its own code, cost,
condition and location). It has NO consumable stock: no quantity, unit, reorder level, supplier master or stock ledger.
So this sheet has none of those columns; "opening stock" does not exist to be imported or to disagree with.

* Category (``AssetCategory``) is resolved by name or code and created on demand (code generated from the name).
* Location (``AssetLocation``) is resolved by name or room number. A name that is only a room of the ``rooms`` sheet
  (same workbook) or an existing seating room is turned into an AssetLocation (type classroom) when the row is applied.
  An unknown location is a warning and the item is saved without one.
* Vendor is free text on the asset (there is no supplier model). Purchase date and cost are required by the model for a
  NEW item; on update a blank cell keeps the existing value. Current value is calculated by the model (and recalculated
  when cost, date or category change).
"""
import re
from decimal import Decimal

from academics.models import RoomLayout
from inventory.models import Asset, AssetCategory, AssetLocation

from ..registry import Column, Dataset, RowError, register

CONDITIONS = tuple(c for c, _ in Asset.CONDITION_CHOICES)
STATUSES = tuple(c for c, _ in Asset.STATUS_CHOICES)
MONEY = Decimal('0.01')

TEXT_FIELDS = ('serial_number', 'vendor_name', 'invoice_number', 'manufacturer', 'model_number', 'notes')


def _check_dates(asset):
    """Same date rule as Asset.clean / the admin API (the update path bypasses the serializer)."""
    if asset.warranty_expiry and asset.purchase_date and asset.warranty_expiry < asset.purchase_date:
        raise RowError('Warranty end date cannot be before the purchase date.')


def _norm(text):
    return (text or '').strip().lower()


class InventoryItemsDataset(Dataset):
    key = 'inventory_items'
    label = 'Inventory items (assets)'
    description = ('Equipment and furniture your school owns, one row per item with its asset tag, category, '
                   'purchase details, condition and location.')
    feeds = 'Inventory and assets, maintenance, transfers, depreciation reports'
    sheet_name = 'Inventory Items'
    order = 90
    soft_depends_on = ('rooms',)
    natural_key = ('asset_code',)
    module_link = '/admin/inventory'
    columns = (
        Column('asset_code', 'Asset code', required=True, max_length=50, example='EXAMPLE-COMP-001',
               aliases=('asset_tag', 'tag', 'item_code', 'sku', 'code'),
               help='Unique asset tag of the item, for example COMP-001. The same code updates that item.'),
        Column('name', 'Item name', required=True, max_length=200, example='Desktop computer',
               aliases=('asset_name', 'item', 'description'), help='What the item is.'),
        Column('category', 'Category', max_length=100, lookup='categories', example='Computers',
               aliases=('asset_category', 'category_name'),
               help='Category name or code (required for a new item). A category that does not exist yet is created.'),
        Column('purchase_date', 'Purchase date', type='date', example='2025-04-15', aliases=('date_of_purchase',),
               help='YYYY-MM-DD. Required for a new item; blank keeps the current date for an existing one.'),
        Column('purchase_cost', 'Purchase cost', type='decimal', min_value=0.01, max_value=99999999.99,
               example='45000', aliases=('unit_cost', 'unit_price', 'cost', 'price'),
               help='Cost of this one item (at least 0.01). Required for a new item.'),
        Column('vendor_name', 'Vendor', max_length=200, example='ABC Traders', aliases=('supplier', 'vendor_supplier'),
               help='Optional. Name of the supplier (free text).'),
        Column('invoice_number', 'Invoice number', max_length=100, example='', aliases=('invoice', 'bill_number'),
               help='Optional.'),
        Column('serial_number', 'Serial number', max_length=100, example='SN123456', aliases=('serial',),
               help='Optional manufacturer serial number.'),
        Column('barcode', 'Barcode', max_length=100, example='', help='Optional. Must be unique in your school.'),
        Column('manufacturer', 'Manufacturer', max_length=200, example='', aliases=('make', 'brand'), help='Optional.'),
        Column('model_number', 'Model number', max_length=100, example='', aliases=('model',), help='Optional.'),
        Column('condition', 'Condition', type='choice', choices=CONDITIONS, example='good',
               choice_aliases={'under repair': 'under_repair', 'brand new': 'new'},
               help='One of: ' + ', '.join(CONDITIONS) + '. Blank = new for new items, keeps the value otherwise.'),
        Column('status', 'Status', type='choice', choices=STATUSES, example='active',
               choice_aliases={'in use': 'in_use', 'under maintenance': 'under_maintenance', 'lost': 'lost',
                               'lost/stolen': 'lost', 'stolen': 'lost'},
               help='One of: ' + ', '.join(STATUSES) + '. Blank = active for new items, keeps the value otherwise.'),
        Column('location', 'Location', max_length=100, lookup='locations', example='Computer Lab',
               aliases=('room', 'store', 'asset_location'),
               help='Optional. Name of an existing inventory location, or a room from the Rooms sheet / your room list.'),
        Column('warranty_expiry', 'Warranty end date', type='date', example='2028-04-14',
               aliases=('warranty_end_date', 'warranty_end', 'warranty'), help='Optional. Cannot be before the purchase date.'),
        Column('notes', 'Notes', example='', help='Optional.'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return Asset.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        return {
            'categories': list(AssetCategory.all_objects.filter(organization=organization, is_active=True)
                               .order_by('name').values_list('name', flat=True)),
            'locations': list(AssetLocation.all_objects.filter(organization=organization, is_active=True)
                              .order_by('name').values_list('name', flat=True)),
        }

    def _existing(self, ctx, code):
        return Asset.all_objects.filter(organization=ctx.organization, asset_code__iexact=code).order_by('created_at').first()

    def _category(self, ctx, text):
        qs = AssetCategory.all_objects.filter(organization=ctx.organization)
        return qs.filter(name__iexact=text).first() or qs.filter(code__iexact=text).first()

    def _location(self, ctx, text):
        qs = AssetLocation.all_objects.filter(organization=ctx.organization)
        return (qs.filter(name__iexact=text).order_by('created_at').first()
                or qs.filter(room_number__iexact=text).order_by('created_at').first())

    def _room_exists(self, ctx, text):
        key = _norm(text)
        if any(_norm(r.values.get('name')) == key for r in ctx.rows('rooms')):
            return True
        return RoomLayout.all_objects.filter(organization=ctx.organization, name__iexact=text).exists()

    def _new_category_code(self, ctx, name):
        base = re.sub(r'[^A-Z0-9]', '', name.upper())[:8] or 'CAT'
        taken = {c.lower() for c in AssetCategory.all_objects.filter(organization=ctx.organization)
                 .values_list('code', flat=True)}
        code, n = base, 1
        while code.lower() in taken:
            n += 1
            code = f'{base[:20 - len(str(n))]}{n}'
        return code

    # ------------------------------------------------------------------ validate
    def validate_row(self, ctx, row):
        v = row.values
        asset = self._existing(ctx, v['asset_code'])
        row.scratch['exists'] = asset is not None
        if asset is None:
            if v.get('purchase_date') is None:
                row.error('purchase_date', 'Purchase date is required for a new item.')
            if v.get('purchase_cost') is None:
                row.error('purchase_cost', 'Purchase cost is required for a new item.')
            if not v.get('category'):
                row.error('category', 'Category is required for a new item.')
        if v.get('purchase_cost') is not None and v['purchase_cost'] != v['purchase_cost'].quantize(MONEY):
            row.error('purchase_cost', 'Use at most two decimal places (for example 1500.50).')
        purchase = v.get('purchase_date') or (asset.purchase_date if asset else None)
        if v.get('warranty_expiry') and purchase and v['warranty_expiry'] < purchase:
            row.error('warranty_expiry', 'Warranty end date cannot be before the purchase date.')
        if v.get('barcode'):
            seen = ctx.memo('inventory_barcodes', dict)
            first = seen.setdefault(v['barcode'].lower(), row.number)
            if first != row.number:
                row.error('barcode', f'Barcode "{v["barcode"]}" is already used in row {first} of this sheet.')
            clash = Asset.all_objects.filter(organization=ctx.organization, barcode=v['barcode'])
            if asset is not None:
                clash = clash.exclude(pk=asset.pk)
            if clash.exists():
                row.error('barcode', f'Barcode "{v["barcode"]}" is already used by another item.')
        if v.get('category') and self._category(ctx, v['category']) is None:
            row.warn('category', f'Category "{v["category"]}" does not exist yet and will be created.')
        if v.get('location') and self._location(ctx, v['location']) is None:
            if self._room_exists(ctx, v['location']):
                row.warn('location', f'"{v["location"]}" will be added as an inventory location (classroom).')
            else:
                row.warn('location', f'Location "{v["location"]}" was not found (not an inventory location or room); '
                                     'the item is saved without a location.')

    def natural_key_of(self, ctx, row):
        key = _norm(row.values.get('asset_code'))
        return (key,) if key else None

    # ------------------------------------------------------------------ desired values
    def _wanted(self, ctx, row):
        """{field: value} the file asks for (filled cells only); category/location as objects or None-if-unresolved."""
        v = row.values
        want = {}
        for f in ('name', 'purchase_date', 'warranty_expiry', 'condition', 'status', *TEXT_FIELDS):
            if v.get(f) is not None:
                want[f] = v[f]
        if v.get('purchase_cost') is not None:
            want['purchase_cost'] = v['purchase_cost'].quantize(MONEY)
        if v.get('barcode'):
            want['barcode'] = v['barcode']
        return want

    def _diff(self, ctx, row, asset):
        changes = {k: val for k, val in self._wanted(ctx, row).items() if getattr(asset, k) != val}
        cat_text = row.values.get('category')
        category = self._category(ctx, cat_text) if cat_text else None
        if cat_text and (category is None or category.pk != asset.category_id):
            changes['category'] = category or cat_text
        loc_text = row.values.get('location')
        if loc_text:
            location = self._location(ctx, loc_text)
            if location is not None:
                if location.pk != asset.location_id:
                    changes['location'] = location
            elif self._room_exists(ctx, loc_text):
                changes['location'] = loc_text
        return changes

    def plan_row(self, ctx, row):
        asset = self._existing(ctx, row.values['asset_code'])
        if asset is None:
            return 'create'
        return 'update' if self._diff(ctx, row, asset) else 'unchanged'

    # ------------------------------------------------------------------ apply
    def _category_obj(self, ctx, value):
        if isinstance(value, AssetCategory):
            return value
        found = self._category(ctx, value)
        if found:
            return found
        return AssetCategory.all_objects.create(organization=ctx.organization, name=value[:100],
                                                code=self._new_category_code(ctx, value))

    def _location_obj(self, ctx, value):
        if isinstance(value, AssetLocation):
            return value
        found = self._location(ctx, value)
        if found:
            return found
        layout = RoomLayout.all_objects.filter(organization=ctx.organization, name__iexact=value).first()
        if layout is None:
            return None
        return AssetLocation.all_objects.create(organization=ctx.organization, name=layout.name[:100],
                                                room_number=layout.name[:50], location_type='classroom')

    def apply_row(self, ctx, row):
        asset = self._existing(ctx, row.values['asset_code'])
        if asset is None:
            return self._create(ctx, row)
        changes = self._diff(ctx, row, asset)
        if not changes:
            return 'unchanged'
        recalc = any(k in changes for k in ('purchase_cost', 'purchase_date', 'category'))
        if 'category' in changes:
            changes['category'] = self._category_obj(ctx, changes['category'])
        if 'location' in changes:
            loc = self._location_obj(ctx, changes['location'])
            if loc is None:
                changes.pop('location')
            else:
                changes['location'] = loc
        for k, val in changes.items():
            setattr(asset, k, val)
        if recalc:
            asset.current_value = asset.calculate_depreciation()
        _check_dates(asset)
        asset.save()
        return 'updated'

    def _create(self, ctx, row):
        v = row.values
        if v.get('purchase_date') is None or v.get('purchase_cost') is None or not v.get('category'):
            raise RowError('Category, purchase date and purchase cost are required for a new item.')
        asset = Asset(organization=ctx.organization, created_by=ctx.user, asset_code=v['asset_code'],
                      category=self._category_obj(ctx, v['category']), current_value=Decimal('0'),
                      **{k: val for k, val in self._wanted(ctx, row).items()})
        if v.get('location'):
            asset.location = self._location_obj(ctx, v['location'])
        asset.save()
        return 'created'


register(InventoryItemsDataset())
