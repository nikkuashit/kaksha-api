from django.apps import AppConfig


class KakshaConfig(AppConfig):
    name = 'kaksha'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # Single place that makes every model FileField/ImageField (including
        # ones added later by other apps) render as a signed URL.
        from rest_framework import serializers
        from .serializer_fields import SignedFileField, SignedImageField
        from django.db import models
        serializers.ModelSerializer.serializer_field_mapping[models.FileField] = SignedFileField
        serializers.ModelSerializer.serializer_field_mapping[models.ImageField] = SignedImageField
