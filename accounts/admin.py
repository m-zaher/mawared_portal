from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Employee, LoginAttempt, OrgUnit, Role, User


@admin.register(OrgUnit)
class OrgUnitAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'parent', 'level', 'is_active')
    list_filter = ('is_active', 'unit_type')
    search_fields = ('code', 'name', 'manager_name')


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ('file_number', 'full_name', 'job_title', 'org_unit_name', 'service_status')
    list_filter = ('service_status', 'org_unit_code')
    search_fields = ('file_number', 'full_name', 'job_title', 'org_unit_name')


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'scope', 'is_system', 'updated_at')
    list_filter = ('scope', 'is_system')
    search_fields = ('name', 'code')


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (
        ('بيانات البوابة', {'fields': ('full_name', 'full_name_en', 'employee_file_number', 'org_unit',
                                      'center_code', 'include_sub_units', 'delegate_to', 'roles')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ('بيانات البوابة', {'fields': ('full_name', 'employee_file_number', 'org_unit', 'roles')}),
    )
    list_display = ('username', 'display_name', 'org_unit', 'is_active')
    list_filter = BaseUserAdmin.list_filter + ('org_unit', 'roles')
    search_fields = ('username', 'full_name', 'employee_file_number')
    filter_horizontal = ('groups', 'user_permissions', 'roles')


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    list_display = ('username', 'ip', 'successful', 'at')
    list_filter = ('successful',)
    search_fields = ('username', 'ip')
    readonly_fields = ('username', 'ip', 'successful', 'user_agent', 'at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
