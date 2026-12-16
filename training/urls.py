from django.urls import path
from django.views.generic import RedirectView

from . import views
from .resources import RESOURCES

app_name = 'training'

urlpatterns = [
    path('', views.TrainingDashboardView.as_view(), name='dashboard'),
    path('records/', views.TrainingRecordsView.as_view(), name='records'),

    path('events/', views.TrainingEventListView.as_view(), name='events'),
    path('events/new/', views.TrainingEventCreateView.as_view(), name='event_create'),
    path('events/<int:pk>/', views.TrainingEventDetailView.as_view(), name='event_detail'),
    path('events/<int:pk>/edit/', views.TrainingEventUpdateView.as_view(), name='event_edit'),
    path('events/<int:pk>/pdf/', views.TrainingEventPdfView.as_view(), name='event_pdf'),
    path('events/<int:pk>/certificates/pdf/', views.EventCertificatesPdfView.as_view(),
         name='event_certificates_pdf'),
    path('events/<int:pk>/items/<slug:item_type>/<int:item_pk>/edit/',
         views.EventItemUpdateView.as_view(), name='event_item_edit'),
    path('events/<int:pk>/items/<slug:item_type>/<int:item_pk>/delete/',
         views.EventItemDeleteView.as_view(), name='event_item_delete'),
    path('events/<int:pk>/evaluations/link/', views.EventEvaluationLinkView.as_view(),
         name='event_evaluation_link'),
    path('events/<int:pk>/evaluations/<int:link_pk>/delete/',
         views.EventEvaluationLinkDeleteView.as_view(), name='event_evaluation_unlink'),

    path('assignment-orders/', views.ContractOrdersView.as_view(), name='assignment_orders'),

    path('plans/', views.PlanListView.as_view(), name='plans'),
    path('plans/new/', views.PlanCreateView.as_view(), name='plan_create'),
    path('plans/<int:pk>/', views.PlanDetailView.as_view(), name='plan_detail'),
    path('plans/<int:pk>/edit/', views.PlanUpdateView.as_view(), name='plan_edit'),
    path('plans/<int:pk>/need-pool/', views.PlanNeedPoolView.as_view(), name='plan_need_pool'),
    path('plans/<int:pk>/pdf/', views.PlanPdfView.as_view(), name='plan_pdf'),

    path('needs-lookups/', views.NeedsLookupsView.as_view(), name='needs_lookups'),
    path('surveys/', views.SurveyListView.as_view(), name='needs_surveys'),
    path('surveys/new/', views.SurveyCreateView.as_view(), name='survey_create'),
    path('surveys/<int:pk>/', views.SurveyDetailView.as_view(), name='survey_detail'),
    path('surveys/<int:pk>/edit/', views.SurveyUpdateView.as_view(), name='survey_edit'),
    path('surveys/<int:pk>/needs/', views.SurveyNeedsView.as_view(), name='survey_needs_table'),
    path('needs/', views.NeedsListView.as_view(), name='needs'),
    path('needs/new/', views.NeedCreateView.as_view(), name='need_create'),
    path('needs/<int:pk>/', views.NeedDetailView.as_view(), name='need_detail'),
    path('needs/<int:pk>/edit/', views.NeedUpdateView.as_view(), name='need_edit'),
    path('my-needs-tasks/', views.MyNeedsTasksView.as_view(), name='my_needs_tasks'),

    path('nominations/', views.NominationListView.as_view(), name='nominations'),
    path('nominations/<int:pk>/', views.NominationDetailView.as_view(), name='nomination_detail'),
    path('my-nominations/', views.MyNominationsView.as_view(), name='my_nominations'),
    path('my-nominations/<int:pk>/apology/', views.NominationApologyView.as_view(), name='nomination_apology'),
    path('my-results/', views.MyResultsView.as_view(), name='my_results'),
    path('my-certificates/', views.MyCertificatesView.as_view(), name='my_certificates'),
    path('certificates/', views.CertificateListView.as_view(), name='certificates'),
    path('certificates/<int:pk>/pdf/', views.CertificatePdfView.as_view(), name='certificate_pdf'),
    path('certificates/<int:pk>/revoke/', views.CertificateRevokeView.as_view(), name='certificate_revoke'),
    path('certificates/verify/', views.CertificateVerifyView.as_view(), name='certificate_verify'),

    path('operations/', views.OperationsListView.as_view(), name='operations'),
    path('operations/<int:pk>/', views.GroupWorkspaceView.as_view(), name='group_workspace'),
    path('operations/<int:pk>/attendance/', views.AttendanceView.as_view(), name='attendance'),
    path('operations/<int:pk>/day-execution/', views.DayExecutionView.as_view(), name='day_execution'),
    path('operations/<int:pk>/certificates/issue/',
         RedirectView.as_view(pattern_name='training:certificate_issue', permanent=False)),
    path('events/groups/<int:pk>/certificates/issue/', views.CertificateIssueView.as_view(),
         name='certificate_issue'),

    path('assessment/', views.AssessmentListView.as_view(), name='assessment'),
    path('assessment/new/', views.AssessmentCreateView.as_view(), name='assessment_create'),
    path('assessment/<int:pk>/edit/', views.AssessmentUpdateView.as_view(), name='assessment_edit'),
    path('assessment/<int:pk>/delete/', views.AssessmentDeleteView.as_view(), name='assessment_delete'),
    path('assessment/<int:pk>/scores/', views.ScoreEntryView.as_view(), name='scores'),
    path('assessment/<int:pk>/calculate/', views.CalculateResultsView.as_view(), name='calculate_results'),
    path('results/', views.ResultsListView.as_view(), name='results'),
    path('results/approve/', views.ResultsApproveView.as_view(), name='results_approve'),

    path('evaluations/', views.EvaluationTemplateListView.as_view(), name='evaluations'),
    path('evaluations/new/', views.EvaluationTemplateCreateView.as_view(), name='evaluation_create'),
    path('evaluations/<int:pk>/', views.EvaluationTemplateDetailView.as_view(), name='evaluation_detail'),
    path('evaluations/<int:pk>/preview/', views.EvaluationPreviewView.as_view(), name='evaluation_preview'),
    path('evaluations/paper/', views.EvaluationPaperView.as_view(), name='evaluation_paper'),
    path('evaluations/paper/print/', views.EvaluationPaperPrintView.as_view(), name='evaluation_paper_print'),
    path('evaluations/paper/batch/', views.EvaluationPaperBatchCreateView.as_view(), name='evaluation_paper_batch'),
    path('evaluation-responses/', views.EvaluationResponseListView.as_view(), name='evaluation_responses'),
    path('evaluation-responses/<int:pk>/', views.EvaluationResponseDetailView.as_view(),
         name='evaluation_response_detail'),
    path('my-evaluations/', views.MyEvaluationsView.as_view(), name='my_evaluations'),
    path('my-evaluations/<int:template_id>/<int:event_id>/', views.EvaluationRespondView.as_view(), name='evaluate'),

    path('rewards/', views.RewardStatementListView.as_view(), name='rewards'),
    path('rewards/settings/', views.RewardSettingListView.as_view(), name='reward_settings'),
    path('rewards/settings/new/', views.RewardSettingCreateView.as_view(), name='reward_setting_create'),
    path('rewards/settings/<int:pk>/edit/', views.RewardSettingUpdateView.as_view(), name='reward_setting_edit'),
    path('rewards/settings/<int:pk>/delete/', views.RewardSettingDeleteView.as_view(), name='reward_setting_delete'),
    path('rewards/statements/', views.RewardStatementListView.as_view(), name='reward_statements'),
    path('rewards/statements/new/', views.RewardStatementCreateView.as_view(), name='reward_statement_create'),
    path('rewards/statements/<int:pk>/', views.RewardStatementDetailView.as_view(), name='reward_statement_detail'),
    path('rewards/statements/<int:pk>/delete/', views.RewardStatementDeleteView.as_view(),
         name='reward_statement_delete'),

    path('registrations/new/', views.RegistrationCreateView.as_view(), name='registration_create'),
    path('my-registrations/', RedirectView.as_view(
        pattern_name='training:my_trainings', permanent=False), name='my_registrations'),

    path('my-trainings/', views.MyTrainingsView.as_view(), name='my_trainings'),
    path('employees/', views.EmployeeRecordsView.as_view(), name='employee_records'),
    path('employees/<str:file_number>/trainings/', views.EmployeeTrainingRecordView.as_view(),
         name='employee_trainings'),
    path('external-trainings/', views.ExternalTrainingListView.as_view(),
         name='external_registrations'),
    path('external-trainings/new/', views.ExternalTrainingCreateView.as_view(),
         name='external_training_create'),
    path('external-trainings/<int:pk>/', views.ExternalTrainingDetailView.as_view(),
         name='external_training_detail'),
    path('external-trainings/<int:pk>/edit/', views.ExternalTrainingUpdateView.as_view(),
         name='external_training_edit'),
    path('external-trainings/<int:pk>/cancel/', views.ExternalTrainingCancelView.as_view(),
         name='external_training_cancel'),
    path('my-trainings/external/new/', RedirectView.as_view(
        pattern_name='training:external_training_create', permanent=False),
        name='external_training_create_legacy'),

    path('timeline/<slug:kind>/<int:pk>/', views.TimelineView.as_view(), name='timeline'),

    path('reports/', views.ReportsView.as_view(), name='reports'),
    path('reports/events/', views.ReportEventsView.as_view(), name='report_events'),
    path('reports/nominations/', views.ReportNominationsView.as_view(), name='report_nominations'),
    path('reports/results/', views.ReportResultsView.as_view(), name='report_results'),
    path('reports/costs/', views.ReportCostsView.as_view(), name='report_costs'),
    path('reports/<slug:kind>/', views.ReportDetailView.as_view(), name='report_kind'),

    # جداول فرعية مضمّنة داخل صفحة المركز — نفس أعمدة وفلاتر شاشات القوائم.
    path('centers/<int:center_pk>/halls/', views.CenterChildrenView.as_view(),
         {'slug': 'halls'}, name='center_halls'),
    path('centers/<int:center_pk>/equipment/', views.CenterChildrenView.as_view(),
         {'slug': 'equipment'}, name='center_equipment'),
    # تجهيزات القاعة داخل صفحة تفاصيلها — قاعة محددة + مشترك بالمركز.
    path('halls/<int:hall_pk>/equipment/', views.HallEquipmentView.as_view(),
         {'slug': 'equipment'}, name='hall_equipment'),
    # احتياجات تجهيزات المركز — تسجيل الاحتياج وتوفير الكميات (جزئي/كامل).
    path('centers/<int:center_pk>/needs/', views.CenterNeedsView.as_view(),
         name='center_needs'),
    path('centers/<int:center_pk>/needs/new/', views.CenterNeedCreateView.as_view(),
         name='center_need_create'),
    path('needs/<int:pk>/fulfill/', views.CenterNeedFulfillView.as_view(),
         name='center_need_fulfill'),
    path('materials/<int:pk>/link-programs/', views.MaterialLinkProgramsView.as_view(),
         name='material_link_programs'),
    path('materials/<int:pk>/programs/', views.MaterialProgramsView.as_view(),
         name='material_programs'),
    path('programs/<int:pk>/jobs/', views.ProgramJobsView.as_view(), name='program_jobs'),
    path('programs/<int:pk>/materials/', views.ProgramMaterialsView.as_view(),
         name='program_materials'),
    path('programs/<int:pk>/events/', views.ProgramEventsView.as_view(),
         name='program_events'),
    path('programs/<int:pk>/versions/', views.ProgramVersionsView.as_view(),
         name='program_versions'),
    path('programs/<int:pk>/link-jobs/', views.ProgramLinkJobsView.as_view(),
         name='program_link_jobs'),
    path('programs/<int:pk>/link-materials/', views.ProgramLinkMaterialsView.as_view(),
         name='program_link_materials'),
]

for slug in RESOURCES:
    name = slug.replace('-', '_')
    urlpatterns += [
        path(f'{slug}/', views.ResourceListView.as_view(), {'slug': slug}, name=name),
        path(f'{slug}/new/', views.ResourceCreateView.as_view(), {'slug': slug}, name=f'{name}_create'),
        path(f'{slug}/<int:pk>/', views.ResourceDetailView.as_view(), {'slug': slug}, name=f'{name}_detail'),
        path(f'{slug}/<int:pk>/edit/', views.ResourceUpdateView.as_view(), {'slug': slug}, name=f'{name}_edit'),
        path(f'{slug}/<int:pk>/delete/', views.ResourceDeleteView.as_view(), {'slug': slug},
             name=f'{name}_delete'),
    ]

urlpatterns += [
    path('hall-bookings/', views.HallScheduleView.as_view(), name='hall_bookings'),
]
