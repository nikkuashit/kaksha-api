from django.contrib import admin

from .models import PlatformMember


@admin.register(PlatformMember)
class PlatformMemberAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'is_active', 'must_change_password', 'created_at')
    list_filter = ('role', 'is_active')
    search_fields = ('user__username', 'user__email')
    raw_id_fields = ('user', 'created_by')


from .models import PlatformSetting, TwoFactor  # noqa: E402


@admin.register(TwoFactor)
class TwoFactorAdmin(admin.ModelAdmin):
    list_display = ('user', 'confirmed_at', 'failed_attempts', 'locked_until')
    readonly_fields = ('user', 'secret_encrypted', 'recovery_hashes', 'last_step', 'confirmed_at', 'created_at')
    exclude = ()

    def has_add_permission(self, request):
        return False


admin.site.register(PlatformSetting)
