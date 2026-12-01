"""Validation + creation helpers for multiple announcement attachments."""
import mimetypes
import os

from django.conf import settings
from rest_framework.exceptions import ValidationError

from visitors.validators import validate_upload
from .models import AnnouncementAttachment

ATTACHMENT_EXTENSIONS = (
    '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp',
    '.doc', '.docx', '.xls', '.xlsx',
)


def max_file_mb():
    return getattr(settings, 'ANNOUNCEMENT_ATTACHMENT_MAX_MB', 10)


def max_files():
    return getattr(settings, 'ANNOUNCEMENT_ATTACHMENT_MAX_COUNT', 10)


def validate_files(announcement, files):
    """Raise ValidationError (400) if `files` break type/size/count limits."""
    if not files:
        raise ValidationError({'files': 'No files were uploaded.'})
    existing = announcement.files.count() if announcement is not None else 0
    if existing + len(files) > max_files():
        raise ValidationError(
            {'files': f'An announcement can have at most {max_files()} attachments.'}
        )
    for f in files:
        try:
            validate_upload(f, ATTACHMENT_EXTENSIONS, max_file_mb())
        except ValidationError as exc:
            raise ValidationError({'files': f'{f.name}: {exc.detail[0]}'})


def create_attachments(announcement, files):
    created = []
    for f in files:
        created.append(AnnouncementAttachment.all_objects.create(
            announcement=announcement,
            organization_id=announcement.organization_id,
            file=f,
            original_name=os.path.basename(f.name)[:255],
            size=f.size or 0,
            content_type=(getattr(f, 'content_type', '') or mimetypes.guess_type(f.name)[0] or '')[:100],
        ))
    return created
