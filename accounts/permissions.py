"""كتالوج الصلاحيات والأدوار — المصدر الوحيد لمعنى كل دور.

تُستخدم القدرات في الواجهة (لإظهار/إخفاء الشاشات والأزرار) وفي الخلفية
(لفحص الوصول قبل تنفيذ أي عملية)، ولا يجوز تكرار تعريفها في أي مكان آخر.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied


class Caps:
    # البوابة
    PORTAL = 'portal.access'
    REQUEST_SUBMIT = 'selfservice.submit'
    REQUEST_MANAGE = 'selfservice.manage'
    TASK_VIEW = 'workflow.view'
    TASK_MANAGE = 'workflow.manage'
    AUDIT_VIEW = 'audit.view'

    # التدريب
    TRAINING_VIEW = 'training.view'
    TRAINING_SELF = 'training.self'
    TRAINING_MASTERS = 'training.masters.manage'
    TRAINING_EVENTS = 'training.events.manage'
    TRAINING_APPROVE = 'training.approve'
    TRAINING_PLANS = 'training.plans.manage'
    TRAINING_NEEDS_ENTER = 'training.needs.enter'
    TRAINING_NEEDS_REVIEW = 'training.needs.review'
    TRAINING_SUPERVISE = 'training.supervise'
    TRAINING_OPERATIONS = 'training.operations.manage'
    TRAINING_NOMINATIONS = 'training.nominations.manage'
    TRAINING_ASSESSMENT = 'training.assessment.manage'
    TRAINING_RESULTS_ENTER = 'training.results.enter'
    TRAINING_COORDINATION = 'training.coordination.manage'
    TRAINING_REWARDS = 'training.rewards.manage'
    TRAINING_REGISTRATIONS = 'training.registrations.manage'
    TRAINING_REPORTS = 'training.reports.view'

    # إدارة النظام والتكامل
    ADMIN = 'system.admin.manage'
    INTEGRATION = 'system.integration.manage'


CAPABILITIES = {
    Caps.PORTAL: 'الدخول إلى البوابة',
    Caps.REQUEST_SUBMIT: 'تقديم طلبات الخدمات الذاتية',
    Caps.REQUEST_MANAGE: 'اعتماد طلبات الخدمات الذاتية',
    Caps.TASK_VIEW: 'عرض مهام دورات العمل الخاصة به',
    Caps.TASK_MANAGE: 'إدارة مهام دورات العمل',
    Caps.AUDIT_VIEW: 'عرض سجل التدقيق',
    Caps.TRAINING_VIEW: 'عرض موديول التدريب',
    Caps.TRAINING_SELF: 'استخدام شاشات التدريب الذاتية (ترشيحاتي وتدريباتي واستبياناتي)',
    Caps.TRAINING_MASTERS: 'إدارة البيانات الأساسية والبرامج والمواد العلمية',
    Caps.TRAINING_EVENTS: 'إنشاء وإدارة الأحداث التدريبية',
    Caps.TRAINING_APPROVE: 'اعتماد الخطط والأحداث والنتائج',
    Caps.TRAINING_PLANS: 'إدارة الخطط التدريبية',
    Caps.TRAINING_NEEDS_ENTER: 'تسجيل الاحتياجات التدريبية',
    Caps.TRAINING_NEEDS_REVIEW: 'مراجعة واعتماد الاحتياجات التدريبية',
    Caps.TRAINING_SUPERVISE: 'الإشراف على طوابير ومهام التدريب',
    Caps.TRAINING_OPERATIONS: 'إدارة تنفيذ المجموعات والحضور',
    Caps.TRAINING_NOMINATIONS: 'إدارة الترشيحات والتفويضات والاعتذارات',
    Caps.TRAINING_ASSESSMENT: 'إدارة الاختبارات والنتائج والشهادات',
    Caps.TRAINING_RESULTS_ENTER: 'إدخال درجات المتدربين واحتساب نتائج مجموعاتهم',
    Caps.TRAINING_COORDINATION: 'إدارة تنسيق التدريب ومتابعة كل المنسقين',
    Caps.TRAINING_REWARDS: 'إدارة استحقاقات المدربين والمنسقين',
    Caps.TRAINING_REGISTRATIONS: 'إدارة طلبات التسجيل الفردي',
    Caps.TRAINING_REPORTS: 'عرض تقارير التدقيق والتقارير التحليلية',
    Caps.ADMIN: 'إدارة المستخدمين والأدوار وإعدادات النظام',
    Caps.INTEGRATION: 'إدارة التكامل مع SAP',
}

MODULES = {
    'portal': 'بوابة خدمات العاملين',
    'training': 'موديول التدريب',
    'system-admin': 'إدارة النظام',
}

# كل قدرة مرتبطة بوحدة؛ لا تُمنح القدرة إلا لمن يملك وحدتها أيضًا.
CAPABILITY_MODULES = {
    Caps.PORTAL: 'portal',
    Caps.REQUEST_SUBMIT: 'portal',
    Caps.REQUEST_MANAGE: 'portal',
    Caps.TASK_VIEW: 'portal',
    Caps.TASK_MANAGE: 'portal',
    Caps.AUDIT_VIEW: 'system-admin',
    Caps.TRAINING_VIEW: 'training',
    Caps.TRAINING_SELF: 'training',
    Caps.TRAINING_MASTERS: 'training',
    Caps.TRAINING_EVENTS: 'training',
    Caps.TRAINING_APPROVE: 'training',
    Caps.TRAINING_PLANS: 'training',
    Caps.TRAINING_NEEDS_ENTER: 'training',
    Caps.TRAINING_NEEDS_REVIEW: 'training',
    Caps.TRAINING_SUPERVISE: 'training',
    Caps.TRAINING_OPERATIONS: 'training',
    Caps.TRAINING_NOMINATIONS: 'training',
    Caps.TRAINING_ASSESSMENT: 'training',
    Caps.TRAINING_RESULTS_ENTER: 'training',
    Caps.TRAINING_COORDINATION: 'training',
    Caps.TRAINING_REWARDS: 'training',
    Caps.TRAINING_REGISTRATIONS: 'training',
    Caps.TRAINING_REPORTS: 'training',
    Caps.ADMIN: 'system-admin',
    Caps.INTEGRATION: 'system-admin',
}

TRAINING_CAPABILITIES = {
    Caps.TRAINING_VIEW,
    Caps.TRAINING_SELF,
    Caps.TRAINING_MASTERS,
    Caps.TRAINING_EVENTS,
    Caps.TRAINING_APPROVE,
    Caps.TRAINING_PLANS,
    Caps.TRAINING_NEEDS_ENTER,
    Caps.TRAINING_NEEDS_REVIEW,
    Caps.TRAINING_SUPERVISE,
    Caps.TRAINING_OPERATIONS,
    Caps.TRAINING_NOMINATIONS,
    Caps.TRAINING_ASSESSMENT,
    Caps.TRAINING_RESULTS_ENTER,
    Caps.TRAINING_COORDINATION,
    Caps.TRAINING_REWARDS,
    Caps.TRAINING_REGISTRATIONS,
    Caps.TRAINING_REPORTS,
}

ALL_CAPABILITIES = list(CAPABILITIES)


def _role(code, name, description, scope, capabilities, modules):
    return {
        'code': code,
        'name': name,
        'description': description,
        'scope': scope,
        'capabilities': capabilities,
        'modules': modules,
    }


ROLES = [
    _role(
        'Admin', 'مدير المنظومة',
        'وصول كامل لكل الوحدات والبيانات وإدارة الصلاحيات والإعدادات.',
        'Global',
        ALL_CAPABILITIES,
        ['portal', 'training', 'system-admin'],
    ),
    _role(
        'BasicDataOfficer', 'مسئول البيانات الأساسية',
        'إدارة البيانات الأساسية والبرامج والمواد العلمية والاحتياجات.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
         Caps.TRAINING_NEEDS_ENTER, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'TrainingPlanner', 'مسئول تخطيط التدريب',
        'التخطيط وحصر الاحتياجات ومراجعتها وإدارة الأحداث والخطط والتقارير.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
         Caps.TRAINING_EVENTS, Caps.TRAINING_APPROVE, Caps.TRAINING_PLANS,
         Caps.TRAINING_NEEDS_ENTER, Caps.TRAINING_NEEDS_REVIEW,
         Caps.TRAINING_OPERATIONS, Caps.TRAINING_NOMINATIONS,
         Caps.TRAINING_RESULTS_ENTER, Caps.TRAINING_COORDINATION,
         Caps.TRAINING_REWARDS, Caps.TRAINING_REGISTRATIONS, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'TrainingSupervisor', 'مشرف التدريب',
        'يرى كل قوائم العمل ومهام التدريب بصفته مشرفًا، ويستقبل التصعيد.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_SUPERVISE,
         Caps.TRAINING_NEEDS_REVIEW, Caps.TRAINING_PLANS,
         Caps.TRAINING_NOMINATIONS, Caps.TRAINING_COORDINATION,
         Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'ProgramOfficer', 'مسئول البرامج',
        'إدارة البرامج التدريبية والبيانات الأساسية المرتبطة بها.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS],
        ['portal', 'training'],
    ),
    _role(
        'EventOfficer', 'مسئول إدارة الأحداث',
        'إنشاء الأحداث وإدارة المجموعات والتنفيذ والنتائج على مستوى الهيئة.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
         Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS,
         Caps.TRAINING_ASSESSMENT, Caps.TRAINING_NOMINATIONS,
         Caps.TRAINING_COORDINATION,
         Caps.TRAINING_REGISTRATIONS, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'ApprovalOfficer', 'مسئول الاعتماد',
        'اعتماد البرامج والخطط والأحداث والنتائج وبيانات المكافآت.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE,
         Caps.TRAINING_REWARDS, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'CenterOfficer', 'مسئول مركز التدريب',
        'إدارة قاعات وتجهيزات المراكز ومتابعة التنفيذ.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
         Caps.TRAINING_OPERATIONS, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'Coordinator', 'منسق التدريب',
        'متابعة تنفيذ المجموعات المسندة إليه داخل وحدته التنظيمية وإدخال الدرجات واحتساب النتائج.',
        'Org',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS,
         Caps.TRAINING_RESULTS_ENTER],
        ['portal', 'training'],
    ),
    _role(
        'Trainer', 'المدرب',
        'الاطلاع على تكليفاته وتسجيل درجات المتدربين.',
        'Org',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_ASSESSMENT],
        ['portal', 'training'],
    ),
    _role(
        'ResultsOfficer', 'مسئول النتائج',
        'احتساب النتائج وإصدار الشهادات وتقارير النتائج.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_ASSESSMENT,
         Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'CostOfficer', 'مسئول التكاليف',
        'متابعة التكاليف والميزانيات وبيانات مكافآت المدربين والمنسقين.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REWARDS,
         Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'UnitManager', 'مدير الوحدة التنظيمية',
        'إدارة احتياجات وترشيحات وحدته التنظيمية فقط.',
        'Org',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
         Caps.TRAINING_NOMINATIONS, Caps.TRAINING_REGISTRATIONS, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'Employee', 'الموظف',
        'بوابة خدمات العاملين وطلباته الشخصية ومتابعة تدريبه.',
        'Org',
        [Caps.PORTAL, Caps.TRAINING_SELF],
        ['portal', 'training'],
    ),
    _role(
        'IntegrationOfficer', 'مسئول التكامل',
        'إدارة التكامل مع SAP ومزامنة البيانات.',
        'Global',
        [Caps.PORTAL, Caps.INTEGRATION, Caps.AUDIT_VIEW],
        ['portal', 'system-admin'],
    ),
    _role(
        'Viewer', 'متصفح فقط (مقيد بالوحدة)',
        'اطلاع للقراءة فقط على بيانات وحدته التنظيمية وتقاريرها.',
        'Org',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'HrOfficer', 'مسئول خدمات العاملين',
        'اعتماد طلبات الخدمات الذاتية والاطلاع على تقارير التدريب.',
        'Global',
        [Caps.PORTAL, Caps.REQUEST_SUBMIT, Caps.REQUEST_MANAGE,
         Caps.TASK_VIEW, Caps.TASK_MANAGE, Caps.AUDIT_VIEW,
         Caps.TRAINING_VIEW, Caps.TRAINING_REPORTS],
        ['portal', 'training', 'system-admin'],
    ),
    _role(
        'RecruitmentOfficer', 'مسئول التوظيف',
        'الاطلاع على تقارير التدريب المرتبطة بالتوظيف.',
        'Global',
        [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REPORTS],
        ['portal', 'training'],
    ),
    _role(
        'ApprovalOfficerLegacy', 'مسئول الاعتماد (توافق سابق)',
        'دور خلفي للتوافق مع البيانات السابقة.',
        'Global',
        [Caps.PORTAL, Caps.REQUEST_MANAGE, Caps.TASK_VIEW],
        ['portal'],
    ),
]

CAPABILITY_CHOICES = [(code, label) for code, label in CAPABILITIES.items()]
MODULE_CHOICES = [(code, label) for code, label in MODULES.items()]


class CapabilityRequiredMixin(LoginRequiredMixin):
    """يفرض تسجيل الدخول والقدرة قبل الوصول إلى العرض، لا يكتفي بإخفاء الروابط.

    - ``capability``: قدرة واحدة إلزامية.
    - ``any_capabilities``: يكفي أن يملك المستخدم إحداها.
    """

    capability: str | None = None
    any_capabilities: tuple[str, ...] = ()

    def has_required_capability(self, user) -> bool:
        if self.capability and not user.has_cap(self.capability):
            return False
        if self.any_capabilities and not user.has_any(*self.any_capabilities):
            return False
        return True

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            if not request.user.is_active:
                raise PermissionDenied('هذا الحساب موقوف، راجع مسؤول النظام.')
            if not self.has_required_capability(request.user):
                raise PermissionDenied('لا تملك صلاحية الوصول إلى هذه الشاشة.')
        return super().dispatch(request, *args, **kwargs)
