from django.contrib import admin

from .models import Task


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('title', 'assignee_role', 'assignee', 'status', 'priority', 'due_at')
    list_filter = ('status', 'priority', 'assignee_role')
    search_fields = ('title', 'description', 'entity_id')
    autocomplete_fields = ('assignee', 'requester')
