from django.contrib import admin

from .models import PlatformMember


@admin.register(PlatformMember)
class PlatformMemberAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'is_active', 'must_change_password', 'created_at')
    list_filter = ('role', 'is_active')
    search_fields = ('user__username', 'user__email')
    raw_id_fields = ('user', 'created_by')
