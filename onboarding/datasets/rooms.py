"""Rooms (seating layouts): one row per room. Natural key: room name.

A RoomLayout is a rows x columns grid of desks (Desk: capacity 1-3, active/inactive for aisles). The sheet creates the
layout and fills the grid with active desks of ``seats_per_desk`` seats (default 2). Classes reference a room by name.

Re-uploading a room only changes its grid when nobody is seated in it: a SeatingAssignment on any desk of the room
means the grid and seat counts are left alone (with a warning); the notes and the active flag are still updated.
"""
from academics.models import Desk, RoomLayout, SeatingAssignment

from ..registry import Column, Dataset, RowError, register

DEFAULT_SEATS = 2
MAX_GRID = 30


class RoomsDataset(Dataset):
    key = 'rooms'
    label = 'Rooms'
    description = 'Classrooms with their desk grid (rows and columns). Classes can then be given a room by name.'
    feeds = 'Seating plans, class room allocation, exam seating'
    sheet_name = 'Rooms'
    order = 12
    natural_key = ('name',)
    module_link = '/admin/room-layouts'
    columns = (
        Column('name', 'Room name', required=True, max_length=100, example='EXAMPLE Room 101',
               aliases=('room', 'room_number', 'layout', 'layout_name'),
               help='Name or number of the room, for example Room 101. The same name updates that room.'),
        Column('rows', 'Rows', type='int', min_value=1, max_value=MAX_GRID, example='5', aliases=('desk_rows',),
               help=f'Number of desk rows from the front to the back (1-{MAX_GRID}). Required for a new room.'),
        Column('columns', 'Desks per row', type='int', min_value=1, max_value=MAX_GRID, example='6',
               aliases=('desks_per_row', 'columns_count', 'seats_per_row'),
               help=f'Number of desks in each row (1-{MAX_GRID}). Required for a new room.'),
        Column('seats_per_desk', 'Seats per desk', type='int', min_value=1, max_value=3, example='2',
               aliases=('capacity', 'desk_capacity'),
               help='How many students sit at one desk (1-3). Blank means 2 for a new room and keeps the current value otherwise.'),
        Column('description', 'Notes', example='', aliases=('notes',), help='Optional note about the room.'),
        Column('is_active', 'Active', type='bool', example='Yes',
               help='Yes or No. Blank keeps the existing value (new rooms are active).'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return RoomLayout.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        return {}

    def _existing(self, ctx, name):
        return RoomLayout.all_objects.filter(organization=ctx.organization, name__iexact=name).order_by('created_at').first()

    # ------------------------------------------------------------------ analysis
    def _fields(self, row):
        fields = {}
        if row.values.get('description') is not None:
            fields['description'] = row.values['description']
        if row.values.get('is_active') is not None:
            fields['is_active'] = row.values['is_active']
        return fields

    def _structure(self, layout, row):
        """-> dict(rows, columns, seats, missing, extra, recap) describing the grid change, or None when it already matches."""
        rows = row.values.get('rows') or layout.rows
        cols = row.values.get('columns') or layout.columns
        seats = row.values.get('seats_per_desk')
        desks = list(layout.desks.all())
        have = {(d.row, d.column): d for d in desks}
        want = {(r, c) for r in range(rows) for c in range(cols)}
        missing, extra = sorted(want - set(have)), sorted(set(have) - want)
        recap = [d for pos, d in have.items() if pos in want and d.is_active and seats and d.capacity != seats]
        if rows == layout.rows and cols == layout.columns and not missing and not extra and not recap:
            return None
        return {'rows': rows, 'columns': cols, 'seats': seats, 'missing': missing, 'extra': extra, 'recap': recap}

    def _seated(self, layout):
        return SeatingAssignment.objects.filter(desk__room_layout=layout).exists()

    # ------------------------------------------------------------------ validate / plan / apply
    def validate_row(self, ctx, row):
        layout = self._existing(ctx, row.values['name'])
        if layout is None:
            for col, label in (('rows', 'Rows'), ('columns', 'Desks per row')):
                if row.values.get(col) is None:
                    row.error(col, f'{label} is required for a new room.')
            return
        if self._structure(layout, row) is not None and self._seated(layout):
            row.warn('rows', f'Students are already seated in "{layout.name}", so its desk grid and seat counts were '
                             'not changed. Only the notes and active flag are updated.')

    def plan_row(self, ctx, row):
        layout = self._existing(ctx, row.values['name'])
        if layout is None:
            return 'create'
        changed = any(getattr(layout, k) != v for k, v in self._fields(row).items())
        if not changed and self._structure(layout, row) is not None and not self._seated(layout):
            changed = True
        return 'update' if changed else 'unchanged'

    def apply_row(self, ctx, row):
        layout = self._existing(ctx, row.values['name'])
        if layout is None:
            rows, cols = row.values.get('rows'), row.values.get('columns')
            if not rows or not cols:
                raise RowError('Rows and Desks per row are required for a new room.')
            layout = RoomLayout.all_objects.create(
                organization=ctx.organization, name=row.values['name'], rows=rows, columns=cols,
                description=row.values.get('description') or '', is_active=row.values.get('is_active') is not False)
            seats = row.values.get('seats_per_desk') or DEFAULT_SEATS
            Desk.objects.bulk_create([Desk(room_layout=layout, row=r, column=c, capacity=seats, is_active=True)
                                      for r in range(rows) for c in range(cols)])
            return 'created'
        changed = False
        for k, v in self._fields(row).items():
            if getattr(layout, k) != v:
                setattr(layout, k, v)
                changed = True
        structure = self._structure(layout, row)
        if structure is not None and not self._seated(layout):
            seats = structure['seats']
            if structure['extra']:
                layout.desks.filter(row__gte=structure['rows']).delete()
                layout.desks.filter(column__gte=structure['columns']).delete()
            Desk.objects.bulk_create([Desk(room_layout=layout, row=r, column=c, capacity=seats or DEFAULT_SEATS, is_active=True)
                                      for r, c in structure['missing']])
            for d in structure['recap']:
                d.capacity = seats
                d.save(update_fields=['capacity'])
            layout.rows, layout.columns = structure['rows'], structure['columns']
            changed = True
        if not changed:
            return 'unchanged'
        layout.save()
        return 'updated'


register(RoomsDataset())
