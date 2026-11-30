from django.contrib import admin
from .models import IDCardSettings


@admin.register(IDCardSettings)
class IDCardSettingsAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'validity_text', 'updated_at']
    readonly_fields = ['created_at', 'updated_at']
    fieldsets = (
        ('Card Content', {
            'fields': ('organization', 'validity_text', 'back_side_text', 'primary_color', 'authority_signature')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

