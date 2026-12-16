from .contracts import ContractOrdersView
from .masters import (
    CenterChildrenView, CenterNeedCreateView, CenterNeedFulfillView, CenterNeedsView,
    HallScheduleView, HallEquipmentView, MaterialLinkProgramsView, MaterialProgramsView,
    ProgramEventsView, ProgramJobsView, ProgramLinkJobsView, ProgramLinkMaterialsView,
    ProgramMaterialsView, ProgramVersionsView,
    ResourceCreateView, ResourceDeleteView, ResourceDetailView, ResourceListView, ResourceUpdateView,
)
from .events import (
    EventEvaluationLinkDeleteView, EventEvaluationLinkView, EventItemDeleteView, EventItemUpdateView,
    TrainingDashboardView, TrainingEventCreateView, TrainingEventDetailView, TrainingEventListView,
    TrainingEventPdfView, TrainingEventUpdateView, TrainingRecordsView,
)
from .plans import PlanCreateView, PlanDetailView, PlanListView, PlanNeedPoolView, PlanPdfView, PlanUpdateView
from .needs import (
    MyNeedsTasksView, NeedCreateView, NeedDetailView, NeedsLookupsView,
    NeedUpdateView, NeedsListView,
    SurveyCreateView, SurveyDetailView, SurveyListView, SurveyNeedsView, SurveyUpdateView,
)
from .nominations import (
    CertificateListView, CertificatePdfView, CertificateRevokeView, EventCertificatesPdfView,
    MyCertificatesView,
    MyNominationsView, MyResultsView, NominationApologyView, NominationDetailView, NominationListView,
)
from .operations import (
    AssessmentCreateView, AssessmentDeleteView, AssessmentListView, AssessmentUpdateView,
    AttendanceView, CalculateResultsView, CertificateIssueView, DayExecutionView,
    GroupWorkspaceView, OperationsListView, ResultsApproveView, ResultsListView,
    ScoreEntryView,
)
from .evaluations import (
    EvaluationPaperBatchCreateView, EvaluationPaperPrintView, EvaluationPaperView,
    EvaluationPreviewView, EvaluationRespondView,
    EvaluationResponseDetailView, EvaluationResponseListView, EvaluationTemplateCreateView,
    EvaluationTemplateDetailView, EvaluationTemplateListView, MyEvaluationsView,
)
from .rewards import (
    RewardSettingCreateView, RewardSettingDeleteView, RewardSettingListView, RewardSettingUpdateView,
    RewardStatementCreateView, RewardStatementDeleteView, RewardStatementDetailView,
    RewardStatementListView,
)
from .registrations import (
    EmployeeRecordsView, EmployeeTrainingRecordView, ExternalTrainingCancelView, ExternalTrainingCreateView,
    ExternalTrainingDetailView, ExternalTrainingListView, ExternalTrainingUpdateView,
    MyTrainingsView, RegistrationCreateView,
)
from .reports import (
    CertificateVerifyView, ReportCostsView, ReportDetailView, ReportEventsView,
    ReportNominationsView, ReportResultsView, ReportsView,
)
from .timeline import TimelineView

__all__ = [name for name in globals() if not name.startswith('_')]
