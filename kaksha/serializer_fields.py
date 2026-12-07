"""DRF file fields that render signed URLs (see kaksha/private_files.py)."""
from rest_framework import serializers

from .private_files import sign_file_url


class _SignedMixin:
    def to_representation(self, value):
        if not value:
            return None
        if not getattr(self, 'use_url', True):
            return value.name
        return sign_file_url(self.context.get('request'), value)


class SignedFileField(_SignedMixin, serializers.FileField):
    pass


class SignedImageField(_SignedMixin, serializers.ImageField):
    pass
