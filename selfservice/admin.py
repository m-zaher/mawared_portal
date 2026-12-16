from django.contrib import admin

from .models import RequestHistory, RequestType, ServiceRequest


class RequestHistoryInline(admin.TabularInline):
    model = RequestHistory
    extra = 0
    readonly_fields = ['actor', 'action', 'from_status', 'to_status', 'note', 'at']
    can_delete = False


@admin.register(RequestType)
class RequestTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'approver_role', 'sla_days', 'is_active']
    list_filter = ['is_active', 'approver_role']
    search_fields = ['name', 'code']


@admin.register(ServiceRequest)
class ServiceRequestAdmin(admin.ModelAdmin):
    list_display = ['number', 'subject', 'requester', 'request_type', 'status', 'priority', 'created_at']
    list_filter = ['status', 'priority', 'request_type']
    search_fields = ['number', 'subject', 'requester__username', 'requester__full_name']
    readonly_fields = ['number', 'submitted_at', 'decided_at', 'decided_by']
    inlines = [RequestHistoryInline]
