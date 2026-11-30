"""
Small shared upload validator for the operations apps (visitors, inventory,
workflows, ...). Checks the file extension against an allow-list and the size
against a limit. The client-supplied content type is not trusted.
"""
import os

from rest_framework import serializers

IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
DOCUMENT_EXTENSIONS = IMAGE_EXTENSIONS + ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt', '.csv')
DEFAULT_MAX_MB = 5


def validate_upload(file, allowed_extensions=DOCUMENT_EXTENSIONS, max_mb=DEFAULT_MAX_MB):
    """Raise serializers.ValidationError unless `file` has an allowed type and size."""
    if file is None:
        return file
    name = getattr(file, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in allowed_extensions:
        raise serializers.ValidationError(
            f"File type '{ext or 'unknown'}' is not allowed. Allowed: {', '.join(allowed_extensions)}."
        )
    size = getattr(file, 'size', 0) or 0
    if size > max_mb * 1024 * 1024:
        raise serializers.ValidationError(f'File too large. Maximum size is {max_mb} MB.')
    return file


def image_upload_validator(file):
    return validate_upload(file, IMAGE_EXTENSIONS)


def document_upload_validator(file):
    return validate_upload(file, DOCUMENT_EXTENSIONS)
