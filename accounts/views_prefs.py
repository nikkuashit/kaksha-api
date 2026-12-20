"""
A person's own conveniences: saved list filters ("saved views") and pinned menu items ("favorites").

    GET/POST   /accounts/saved-views/?screen=students|employees        list / save the current filters under a name
    PATCH/DELETE /accounts/saved-views/<id>/                            rename / remove
    GET/PUT    /accounts/favorites/                                     the ordered list / replace it

Always private to the signed-in person and to ONE school (a super admin who switches schools keeps separate sets).
Saved filters are checked against a short whitelist per screen, so a stored view can never carry anything a list
screen would not itself send.
"""
import re
import uuid

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from .models import SavedView, UserFavorite
from .permissions import get_role

NAME_MAX = 60
ITEM_ID = re.compile(r'^[a-z0-9][a-z0-9\-/]{0,79}$')
STUDENT_STATUSES = ('active', 'inactive', 'graduated', 'transferred')

# screen -> {param: kind}. kinds: text (<=100 chars), uuid, choice:<a|b|c>, flag (only 'true')
WHITELIST = {
    'students': {'search': 'text', 'section': 'uuid', 'status': 'choice:' + '|'.join(STUDENT_STATUSES), 'rte': 'flag'},
    'employees': {'search': 'text', 'department': 'uuid', 'status': 'choice:active|on_leave|resigned|terminated|retired'},
}


class _Own(IsAuthenticated):
    """Office and teaching staff only: parents, students and drivers have no lists to save."""
    def has_permission(self, request, view):
        return super().has_permission(request, view) and get_role(request.user) not in ('parent', 'student', 'driver', None)


def clean_params(screen, raw):
    """-> dict of valid, non-empty params. Anything not on the whitelist, or malformed, is a 400-style error."""
    if not isinstance(raw, dict):
        raise _bad('params', 'Send the filters as an object.')
    allowed, out = WHITELIST[screen], {}
    for key, value in raw.items():
        kind = allowed.get(key)
        if kind is None:
            raise _bad('params', f'"{key}" cannot be saved in a view.')
        text = '' if value is None else str(value).strip()
        if not text:
            continue
        if kind == 'text':
            if len(text) > 100:
                raise _bad('params', f'"{key}" is too long.')
        elif kind == 'uuid':
            try:
                text = str(uuid.UUID(text))
            except ValueError:
                raise _bad('params', f'"{key}" is not a valid id.')
        elif kind == 'flag':
            if text.lower() not in ('true', '1'):
                continue
            text = 'true'
        elif kind.startswith('choice:') and text not in kind[7:].split('|'):
            raise _bad('params', f'"{key}" must be one of {", ".join(kind[7:].split("|"))}.')
        out[key] = text
    return out


class _Invalid(Exception):
    def __init__(self, field, message):
        self.body = {field: [message]}


def _bad(field, message):
    return _Invalid(field, message)


def _row(v):
    return {'id': str(v.pk), 'screen': v.screen, 'name': v.name, 'params': v.params}


def _mine(request, org):
    return SavedView.objects.filter(user=request.user, organization=org)


class SavedViewsView(APIView):
    permission_classes = [_Own, IsSameTenant]

    def get(self, request):
        org = require_organization(request)
        qs = _mine(request, org)
        screen = request.query_params.get('screen')
        if screen:
            qs = qs.filter(screen=screen)
        return Response({'results': [_row(v) for v in qs]})

    def post(self, request):
        org = require_organization(request)
        data = request.data if hasattr(request.data, 'get') else {}
        screen = data.get('screen')
        if screen not in WHITELIST:
            return Response({'screen': ['Choose students or employees.']}, status=status.HTTP_400_BAD_REQUEST)
        name = ' '.join(str(data.get('name') or '').split())
        if not name or len(name) > NAME_MAX:
            return Response({'name': [f'Give the view a name of up to {NAME_MAX} characters.']}, status=status.HTTP_400_BAD_REQUEST)
        try:
            params = clean_params(screen, data.get('params', {}))
        except _Invalid as exc:
            return Response(exc.body, status=status.HTTP_400_BAD_REQUEST)
        if not params:
            return Response({'params': ['There are no filters to save: set a filter first.']}, status=status.HTTP_400_BAD_REQUEST)
        mine = _mine(request, org).filter(screen=screen)
        if mine.filter(name__iexact=name).exists():
            return Response({'name': ['You already have a view with this name.']}, status=status.HTTP_400_BAD_REQUEST)
        if mine.count() >= SavedView.MAX_PER_SCREEN:
            return Response({'detail': f'You can keep up to {SavedView.MAX_PER_SCREEN} saved views here. Remove one first.'},
                            status=status.HTTP_400_BAD_REQUEST)
        view = SavedView.objects.create(user=request.user, organization=org, screen=screen, name=name, params=params)
        return Response(_row(view), status=status.HTTP_201_CREATED)


class SavedViewDetailView(APIView):
    permission_classes = [_Own, IsSameTenant]

    def _get(self, request, pk):
        try:
            return _mine(request, require_organization(request)).filter(pk=pk).first()
        except Exception:
            return None

    def patch(self, request, pk):
        view = self._get(request, pk)
        if view is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        name = ' '.join(str((request.data or {}).get('name') or '').split())
        if not name or len(name) > NAME_MAX:
            return Response({'name': [f'Give the view a name of up to {NAME_MAX} characters.']}, status=status.HTTP_400_BAD_REQUEST)
        if _mine(request, view.organization).filter(screen=view.screen, name__iexact=name).exclude(pk=view.pk).exists():
            return Response({'name': ['You already have a view with this name.']}, status=status.HTTP_400_BAD_REQUEST)
        view.name = name
        view.save(update_fields=['name'])
        return Response(_row(view))

    def delete(self, request, pk):
        view = self._get(request, pk)
        if view is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        view.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FavoritesView(APIView):
    permission_classes = [_Own, IsSameTenant]

    @staticmethod
    def _items(request, org):
        return [f.item_id for f in UserFavorite.objects.filter(user=request.user, organization=org)]

    def get(self, request):
        return Response({'items': self._items(request, require_organization(request))})

    def put(self, request):
        org = require_organization(request)
        raw = (request.data or {}).get('items') if hasattr(request.data, 'get') else None
        if not isinstance(raw, list):
            return Response({'items': ['Send the ordered list of pinned items.']}, status=status.HTTP_400_BAD_REQUEST)
        items = []
        for value in raw:
            text = str(value).strip().lower()
            if not ITEM_ID.match(text):
                return Response({'items': [f'"{str(value)[:30]}" is not a valid menu item.']}, status=status.HTTP_400_BAD_REQUEST)
            if text not in items:
                items.append(text)
        if len(items) > UserFavorite.MAX_PER_USER:
            return Response({'items': [f'You can pin up to {UserFavorite.MAX_PER_USER} items.']}, status=status.HTTP_400_BAD_REQUEST)
        UserFavorite.objects.filter(user=request.user, organization=org).delete()
        UserFavorite.objects.bulk_create([UserFavorite(user=request.user, organization=org, item_id=i, position=n)
                                          for n, i in enumerate(items)])
        return Response({'items': items})
