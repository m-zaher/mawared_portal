from django.db.models import Q

from accounts.models import OrgUnit
from accounts.permissions import Caps


def scope_codes(user):
    """أكواد الوحدات التي يراها المستخدم، أو None للوصول الكامل، أو [] للمنع."""
    if user.is_superuser or user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE):
        return None
    if not user.org_unit_id:
        return []
    if user.include_sub_units:
        return list(user.org_unit.descendants.values_list('code', flat=True))
    return [user.org_unit.code]


def _org_file_numbers(codes):
    """أرقام ملفات موظفي الوحدة — لربط المنسقين (الذين لا يحملون كود وحدة) بنطاقهم."""
    from accounts.models import Employee
    return Employee.objects.filter(org_unit_code__in=codes).values('file_number')


def event_in_scope(user, event) -> bool:
    return scoped_events(user).filter(pk=event.pk).exists()


def hall_schedule_events(user):
    """أحداث جدول القاعات: إدارة التنفيذ ترى الجميع، وغيرها يرى أحداث نطاقه."""
    from .models import TrainingEvent

    if user.is_global or user.has_cap(Caps.TRAINING_OPERATIONS):
        return TrainingEvent.objects.all()
    return scoped_events(user)


def _responsible_unit_pairs(user):
    from .models import NeedsSurveyDelegation, NeedsSurveyUnit

    pairs = set(NeedsSurveyDelegation.objects.filter(
        username=user.username,
    ).values_list('survey_unit__cycle_id', 'survey_unit__org_unit_code'))
    managed = Q(assignee_username=user.username)
    if user.employee_file_number:
        managed |= Q(manager_file_number=user.employee_file_number)
    pairs.update(NeedsSurveyUnit.objects.filter(managed).values_list('cycle_id', 'org_unit_code'))

    approver_codes = set()
    if user.org_unit_id and 'UnitManager' in user.role_codes:
        approver_codes.add(user.org_unit.code)
    if user.employee_file_number:
        approver_codes.update(OrgUnit.objects.filter(
            manager_file_number=user.employee_file_number,
        ).values_list('code', flat=True))
    if approver_codes:
        pairs.update(NeedsSurveyUnit.objects.filter(
            request__approver_org_unit_code__in=approver_codes,
        ).values_list('cycle_id', 'org_unit_code'))
    return pairs


def survey_unit_scope_q(user):
    if user.is_superuser or user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE):
        return None
    codes = scope_codes(user)
    query = Q(org_unit_code__in=codes) if codes else Q(pk__in=[])
    for cycle_id, code in _responsible_unit_pairs(user):
        query |= Q(cycle_id=cycle_id, org_unit_code=code)
    return query


def training_need_scope_q(user):
    if user.is_superuser or user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE):
        return None
    codes = scope_codes(user)
    query = Q(org_unit_code__in=codes) if codes else Q(pk__in=[])
    for cycle_id, code in _responsible_unit_pairs(user):
        query |= Q(cycle_id=cycle_id, org_unit_code=code)
    return query


def can_enter_need_unit(user, cycle_id, org_unit_code) -> bool:
    from .models import NeedsSurveyUnit

    scope = survey_unit_scope_q(user)
    queryset = NeedsSurveyUnit.objects.filter(cycle_id=cycle_id, org_unit_code=org_unit_code)
    return queryset.exists() if scope is None else queryset.filter(scope).exists()


def need_in_scope(user, need) -> bool:
    from .models import TrainingNeed

    scope = training_need_scope_q(user)
    if scope is None:
        return True
    return TrainingNeed.objects.filter(scope, pk=need.pk).exists()


def plan_in_scope(user, plan) -> bool:
    return scoped_plans(user).filter(pk=plan.pk).exists()


def scoped_plans(user):
    from .models import TrainingPlan

    queryset = TrainingPlan.objects.all()
    codes = scope_codes(user)
    if codes is None:
        return queryset
    # يظل منشئ المسودة قادرًا على استكمالها قبل إضافة أول بند.
    return queryset.filter(
        Q(created_by=user) | Q(items__units__code__in=codes)).distinct()


def results_entry_allowed(user, group) -> bool:
    """إدخال الدرجات واحتساب النتائج: مسؤول التقييم بنطاقه، أو منسق مكلف بالمجموعة."""
    if user.is_global or user.is_superuser or user.has_cap(Caps.TRAINING_SUPERVISE):
        return True
    if user.has_cap(Caps.TRAINING_ASSESSMENT):
        return event_in_scope(user, group.event)
    if not user.employee_file_number:
        return False
    from .models import GroupCoordinator
    return GroupCoordinator.objects.filter(
        Q(coordinator_file_number=user.employee_file_number)
        | Q(coordinator__file_number=user.employee_file_number),
        group=group,
    ).exists()


def scoped_events(user):
    from training.models import TrainingEvent

    queryset = TrainingEvent.objects.all()
    codes = scope_codes(user)
    if codes is None:
        return queryset
    query = (Q(created_by=user)
             | Q(target_units__org_unit_code__in=codes)
             | Q(groups__trainers__trainer__org_unit_code__in=codes)
             | Q(groups__coordinators__coordinator_file_number__in=_org_file_numbers(codes)))
    if user.employee_file_number:
        query |= Q(owner_file_number=user.employee_file_number)
        query |= Q(groups__coordinators__coordinator_file_number=user.employee_file_number)
    return queryset.filter(query).distinct()


_CERTIFICATE_PRINT_CAPS = (
    Caps.TRAINING_ASSESSMENT, Caps.TRAINING_OPERATIONS,
    Caps.TRAINING_RESULTS_ENTER, Caps.TRAINING_REGISTRATIONS)


def can_print_certificate(user, event) -> bool:
    """يطابق صلاحية تحميل الشهادة الفردية (CertificatePdfView) لغير المالك —
    يُستخدم لإخفاء أزرار الطباعة عن المشاهدين غير المخوّلين بدل 403."""
    if user.is_global:
        return True
    return bool(event is not None and event_in_scope(user, event)
                and user.has_any(*_CERTIFICATE_PRINT_CAPS))


def can_print_event_certificates(user, event) -> bool:
    """يطابق صلاحية ملف شهادات الحدث الجماعي (EventCertificatesPdfView)."""
    if user.is_global:
        return True
    return bool(event is not None and event_in_scope(user, event)
                and user.has_any(*_CERTIFICATE_PRINT_CAPS,
                                 Caps.TRAINING_APPROVE, Caps.TRAINING_EVENTS))
