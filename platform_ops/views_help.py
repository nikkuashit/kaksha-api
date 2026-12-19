"""Knowledge base: help articles. Staff write them (/platform/articles/); every signed-in school user reads the
published ones (/support/help/). Articles are plain text; they hold no school data."""
from django.utils.text import slugify
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.audit import record_audit

from .models import Article
from .permissions import HasCapability


class Page(PageNumberPagination):
    page_size = 50


def _row(a, full=True):
    out = {'id': a.id, 'title': a.title, 'slug': a.slug, 'category': a.category, 'sort_order': a.sort_order,
           'published': a.published, 'updated_at': a.updated_at}
    if full:
        out['body'] = a.body
    return out


def _clean(data, article=None):
    values, errors = {}, {}
    partial = article is not None
    for key, limit in (('title', 200), ('body', 20000), ('category', 60)):
        if key in data or (not partial and key != 'category'):
            v = str(data.get(key) or '').strip()
            if key != 'category' and not v:
                errors[key] = ['This field is required.']
            elif len(v) > limit:
                errors[key] = [f'At most {limit} characters.']
            values[key] = v
    if 'published' in data:
        values['published'] = data['published'] is True
    if 'sort_order' in data:
        try:
            values['sort_order'] = max(0, min(10000, int(data['sort_order'])))
        except (TypeError, ValueError):
            errors['sort_order'] = ['Give a whole number.']
    slug = slugify(str(data.get('slug') or '')) if data.get('slug') else (None if partial else slugify(values.get('title', '')))
    if slug is not None:
        if not slug:
            errors['slug'] = ['Use letters and numbers.']
        elif Article.objects.filter(slug=slug).exclude(pk=article.pk if article else None).exists():
            errors['slug'] = ['Another article already uses this address.']
        values['slug'] = slug
    return values, errors


class ArticlesView(APIView):
    """GET /platform/articles/?q= ; POST creates (capability kb.write)."""
    permission_classes = [IsAuthenticated, HasCapability('kb.write')]

    def get(self, request):
        qs = Article.objects.all()
        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(title__icontains=q)
        page = Page()
        rows = page.paginate_queryset(qs, request, view=self)
        return page.get_paginated_response([_row(a, full=False) for a in rows])

    def post(self, request):
        values, errors = _clean(request.data)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        a = Article.objects.create(updated_by=request.user, **values)
        record_audit(request, None, 'create', a)
        return Response(_row(a), status=status.HTTP_201_CREATED)


class ArticleView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('kb.write')]

    def get(self, request, pk):
        a = Article.objects.filter(pk=pk).first()
        return Response(_row(a)) if a else Response({'detail': 'Not found.'}, status=404)

    def patch(self, request, pk):
        a = Article.objects.filter(pk=pk).first()
        if not a:
            return Response({'detail': 'Not found.'}, status=404)
        values, errors = _clean(request.data, a)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        for k, v in values.items():
            setattr(a, k, v)
        a.updated_by = request.user
        a.save()
        record_audit(request, None, 'update', a)
        return Response(_row(a))

    def delete(self, request, pk):
        a = Article.objects.filter(pk=pk).first()
        if not a:
            return Response({'detail': 'Not found.'}, status=404)
        record_audit(request, None, 'delete', a)
        a.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SchoolHelpView(APIView):
    """GET /support/help/?q= : published articles, titles only (any signed-in school user)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Article.objects.filter(published=True)
        q = (request.query_params.get('q') or '').strip()
        if q:
            from django.db.models import Q
            qs = qs.filter(Q(title__icontains=q) | Q(body__icontains=q))
        return Response({'results': [_row(a, full=False) for a in qs[:200]]})


class SchoolHelpArticleView(APIView):
    """GET /support/help/<slug>/ : one published article with its text."""
    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        a = Article.objects.filter(slug=slug, published=True).first()
        return Response(_row(a)) if a else Response({'detail': 'Not found.'}, status=404)
