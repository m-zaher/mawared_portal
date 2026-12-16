from django.contrib import admin

from .models import (
    Announcement, AuditLog, City, Governorate, Notification, NotificationTemplate, PostalRegion,
    ReferenceItem, SystemSetting,
)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('at', 'action', 'module', 'username', 'entity', 'entity_id', 'status_code', 'duration_ms', 'ip')
    list_filter = ('action', 'module', 'entity', 'severity')
    search_fields = ('username', 'entity', 'entity_id', 'details', 'path')
    date_hierarchy = 'at'
    readonly_fields = [field.name for field in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('title', 'user', 'category', 'module', 'read_at', 'at')
    list_filter = ('category', 'module', 'read_at')
    search_fields = ('title', 'body', 'user__username')
    autocomplete_fields = ('user',)


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'channel', 'is_active', 'updated_at')
    list_filter = ('channel', 'is_active')
    search_fields = ('code', 'name', 'subject')


@admin.register(SystemSetting)
class SystemSettingAdmin(admin.ModelAdmin):
    list_display = ('key', 'group', 'value', 'value_type', 'updated_at')
    list_filter = ('group', 'value_type')
    search_fields = ('key', 'label', 'description')


@admin.register(ReferenceItem)
class ReferenceItemAdmin(admin.ModelAdmin):
    list_display = ('set', 'code', 'name', 'sort_order', 'is_active')
    list_filter = ('set', 'is_active')
    search_fields = ('set', 'code', 'name')


@admin.register(PostalRegion)
class PostalRegionAdmin(admin.ModelAdmin):
    list_display = ('code', 'name')
    search_fields = ('code', 'name')


@admin.register(Governorate)
class GovernorateAdmin(admin.ModelAdmin):
    list_display = ('code', 'name')
    search_fields = ('code', 'name')


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ('name', 'governorate', 'is_active')
    list_filter = ('governorate', 'is_active')
    search_fields = ('name', 'governorate__name')


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ('code', 'job_title', 'unit_name', 'status', 'to_date', 'is_active')
    list_filter = ('status', 'is_active')
    search_fields = ('code', 'job_title', 'unit_name')
