from django.contrib import admin

from .models import (
    AssessmentTest, Certificate, Contract, Coordinator, CenterEquipment, EquipmentType, EventGroup,
    EvaluationTemplate, ExternalEntity, ExternalEntityType, GroupCoordinator, GroupTrainer, Hall, HallBooking, JobTitle,
    MaterialVersion, NeedsSurveyCycle, Nomination, NominationRequest, RewardSetting, RewardStatement,
    SapSyncLog, SapTransferLog, ScientificMaterial, Trainer, TrainingCategory,
    TrainingCenter, TrainingEvent, TrainingNeed, TrainingPlan, TrainingPlanItem, TrainingProgram,
    TrainingResult,
)


@admin.register(TrainingCategory)
class TrainingCategoryAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'parent', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(TrainingCenter)
class TrainingCenterAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'governorate', 'manager_name', 'status')
    list_filter = ('status', 'governorate')
    search_fields = ('code', 'name', 'address', 'manager_name')


@admin.register(Hall)
class HallAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'center', 'hall_type', 'capacity', 'status')
    list_filter = ('status', 'hall_type', 'center')
    search_fields = ('code', 'name', 'center__name')


@admin.register(EquipmentType)
class EquipmentTypeAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'unit', 'is_active')
    search_fields = ('code', 'name')


@admin.register(ExternalEntityType)
class ExternalEntityTypeAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    search_fields = ('code', 'name')


@admin.register(CenterEquipment)
class CenterEquipmentAdmin(admin.ModelAdmin):
    list_display = ('center', 'equipment_type', 'hall', 'total_qty', 'usable_qty', 'status')
    list_filter = ('status', 'center')
    search_fields = ('center__name', 'equipment_type__name')


@admin.register(Trainer)
class TrainerAdmin(admin.ModelAdmin):
    list_display = ('file_number', 'full_name', 'status', 'accreditation_expiry', 'sap_synced_at')
    list_filter = ('status',)
    search_fields = ('file_number', 'full_name', 'job_title')
    readonly_fields = ('full_name', 'job_title', 'org_unit_code', 'org_unit_name', 'phone', 'email',
                       'sap_synced_at')

    def has_add_permission(self, request):
        return False


@admin.register(Coordinator)
class CoordinatorAdmin(admin.ModelAdmin):
    list_display = ('file_number', 'full_name', 'coordination_type', 'is_active', 'sap_synced_at')
    list_filter = ('is_active', 'coordination_type')
    search_fields = ('file_number', 'full_name')
    readonly_fields = ('full_name', 'job_title', 'sap_synced_at')

    def has_add_permission(self, request):
        return False


@admin.register(ExternalEntity)
class ExternalEntityAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'entity_type', 'status')
    list_filter = ('status', 'entity_type')
    search_fields = ('code', 'name', 'contact_person')


@admin.register(Contract)
class ContractAdmin(admin.ModelAdmin):
    list_display = ('contract_no', 'external_entity', 'start_date', 'end_date', 'status')
    list_filter = ('status',)
    search_fields = ('contract_no', 'external_entity__name')


@admin.register(ScientificMaterial)
class ScientificMaterialAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'category', 'is_active')
    list_filter = ('is_active', 'category')
    search_fields = ('code', 'name')


@admin.register(MaterialVersion)
class MaterialVersionAdmin(admin.ModelAdmin):
    list_display = ('material', 'version_no', 'issue_date', 'status')
    list_filter = ('status',)
    search_fields = ('material__name', 'version_no')


@admin.register(JobTitle)
class JobTitleAdmin(admin.ModelAdmin):
    list_display = ('name', 'sap_code', 'is_active')
    search_fields = ('name', 'sap_code')


@admin.register(TrainingProgram)
class TrainingProgramAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'category', 'pass_method', 'status')
    list_filter = ('status', 'category', 'pass_method')
    search_fields = ('code', 'name', 'description')


@admin.register(NeedsSurveyCycle)
class NeedsSurveyCycleAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'target_year', 'start_date', 'end_date', 'status')
    list_filter = ('status', 'target_year')
    search_fields = ('code', 'name')


@admin.register(TrainingNeed)
class TrainingNeedAdmin(admin.ModelAdmin):
    list_display = ('code', 'title', 'org_unit_code', 'priority', 'target_count', 'status')
    list_filter = ('status', 'priority')
    search_fields = ('code', 'title', 'org_unit_name')


@admin.register(TrainingPlan)
class TrainingPlanAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'year', 'status')
    list_filter = ('status', 'year')
    search_fields = ('code', 'name')


@admin.register(TrainingPlanItem)
class TrainingPlanItemAdmin(admin.ModelAdmin):
    list_display = ('title', 'plan', 'program', 'target_count', 'status')
    list_filter = ('status',)
    search_fields = ('title', 'plan__name', 'program__name')


@admin.register(TrainingEvent)
class TrainingEventAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'program', 'delivery_type', 'start_date', 'end_date', 'status')
    list_filter = ('status', 'delivery_type', 'program')
    search_fields = ('code', 'name', 'program__name')


@admin.register(EventGroup)
class EventGroupAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'event', 'start_date', 'capacity', 'center', 'status')
    list_filter = ('status', 'center')
    search_fields = ('code', 'name', 'event__name')


@admin.register(GroupTrainer)
class GroupTrainerAdmin(admin.ModelAdmin):
    list_display = ('group', 'trainer_name', 'assignment_type', 'calculated_hours', 'confirmation_status')
    list_filter = ('assignment_type', 'confirmation_status')
    search_fields = ('trainer_name', 'group__name')


@admin.register(GroupCoordinator)
class GroupCoordinatorAdmin(admin.ModelAdmin):
    list_display = ('group', 'name', 'role', 'calculated_hours')
    list_filter = ('role',)
    search_fields = ('name', 'group__name')


@admin.register(NominationRequest)
class NominationRequestAdmin(admin.ModelAdmin):
    list_display = ('event', 'org_unit_name', 'requested_count', 'status', 'deadline')
    list_filter = ('status',)
    search_fields = ('event__code', 'event__name', 'org_unit_name')


@admin.register(Nomination)
class NominationAdmin(admin.ModelAdmin):
    list_display = ('event', 'employee_name', 'group', 'status', 'is_waitlist')
    list_filter = ('status', 'is_waitlist')
    search_fields = ('event__code', 'employee_file_number', 'employee_name')


@admin.register(AssessmentTest)
class AssessmentTestAdmin(admin.ModelAdmin):
    list_display = ('name', 'group', 'test_type', 'test_date', 'max_score', 'pass_score')
    list_filter = ('test_type',)
    search_fields = ('name', 'group__name')


@admin.register(TrainingResult)
class TrainingResultAdmin(admin.ModelAdmin):
    list_display = ('employee_name', 'event', 'group', 'status', 'final_score', 'approved')
    list_filter = ('status', 'approved')
    search_fields = ('employee_file_number', 'employee_name', 'event__code')


@admin.register(Certificate)
class CertificateAdmin(admin.ModelAdmin):
    list_display = ('code', 'employee_name', 'program_name', 'type', 'issued_at', 'revoked')
    list_filter = ('type', 'revoked')
    search_fields = ('code', 'employee_file_number', 'employee_name')


@admin.register(EvaluationTemplate)
class EvaluationTemplateAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'type', 'audience', 'status')
    list_filter = ('type', 'audience', 'status')
    search_fields = ('code', 'name')


@admin.register(RewardSetting)
class RewardSettingAdmin(admin.ModelAdmin):
    list_display = ('category', 'calculation_method', 'hourly_rate', 'max_amount_monthly', 'active')
    list_filter = ('category', 'active')


@admin.register(RewardStatement)
class RewardStatementAdmin(admin.ModelAdmin):
    list_display = ('code', 'category', 'year', 'month', 'total_amount', 'status')
    list_filter = ('category', 'status', 'year')
    readonly_fields = ('code', 'status', 'total_hours', 'total_amount', 'policy_snapshot',
                       'source_signature', 'generated_at', 'submitted_at', 'submitted_by',
                       'approved_at', 'approved_by', 'return_reason')

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status != 'Draft':
            return tuple(field.name for field in obj._meta.fields)
        return self.readonly_fields

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and (obj is None or obj.status == 'Draft')

    actions = None


@admin.register(HallBooking)
class HallBookingAdmin(admin.ModelAdmin):
    list_display = ('title', 'hall', 'start_at', 'end_at', 'expected_attendees', 'status')
    list_filter = ('status', 'hall__center')
    search_fields = ('title', 'hall__name')


@admin.register(SapTransferLog)
class SapTransferLogAdmin(admin.ModelAdmin):
    list_display = ('source', 'employee_file_number', 'program_name', 'status', 'attempts', 'processed_at')
    list_filter = ('status', 'source')
    search_fields = ('employee_file_number', 'program_name')


@admin.register(SapSyncLog)
class SapSyncLogAdmin(admin.ModelAdmin):
    list_display = ('entity', 'status', 'received', 'created', 'updated', 'started_at')
    list_filter = ('status', 'entity')
