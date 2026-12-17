import json
import re
from typing import ClassVar

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Exists, OuterRef, ProtectedError, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime, parse_time
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.models import Employee, OrgUnit, User
from accounts.permissions import CapabilityRequiredMixin, Caps
from core.models import Notification
from core.pdf import pdf_date, pdf_datetime, pdf_response, pdf_time, user_display_name
from core.services import audit, complete_notifications, notify, notify_role
from core.table import Column, TableMixin, export_csv_sections, export_xlsx_sections

from ..access import (can_print_certificate, can_print_event_certificates,
                      event_in_scope, scope_codes, scoped_events, scoped_plans)
from ..forms import build_model_form
from ..models import (
    DELIVERY_TYPE_CHOICES,
    EVALUATION_TYPES,
    EVENT_STATUS_CHOICES,
    NEED_STATUS_CHOICES,
    NOMINATION_STATUS_CHOICES,
    PLAN_STATUS_CHOICES,
    PRIORITY_CHOICES,
    AttendanceRecord,
    AssessmentTest,
    CenterEquipment,
    Certificate,
    Contract,
    ContractProgram,
    Coordinator,
    EquipmentType,
    EvaluationPaperForm,
    EvaluationResponse,
    EvaluationTemplate,
    EventChangeRequest,
    EventCost,
    EventDay,
    EventEvaluationLink,
    EventGroup,
    EventSession,
    EventStateHistory,
    EventTargetUnit,
    ExternalEntity,
    GroupCoordinator,
    GroupEquipment,
    GroupIssue,
    GroupMaterial,
    GroupTargetAllocation,
    GroupTrainer,
    Hall,
    MaterialVersion,
    NameOf,
    Nomination,
    NominationApology,
    NominationDelegation,
    NominationRequest,
    SapTransferLog,
    ScientificMaterial,
    Statuses,
    Trainer,
    TrainingCenter,
    TrainingEvent,
    TrainingNeed,
    TrainingPlanItem,
    TrainingProgram,
    TrainingResult,
    active_results,
)
from .contracts import _usage_map
from .evaluations import pin_template_version
from .masters import ModalFormMixin
from .nominations import (
    APOLOGY_BLOCKED_EVENT_STATUSES,
    APOLOGY_REASON_LABELS,
    APOLOGY_REASONS,
    CLOSED_NOMINATION_STATUSES,
)
from .operations import (
    employee_page,
    employee_search,
    result_certificate_type,
    apply_group_ops,
    approve_event_results,
    event_missing_results,
    event_results_error,
    purge_nomination_outcomes,
    recalc_group_hours,
)

EVENT_TABS = {
    'overview', 'groups', 'schedule', 'team', 'resources', 'costs',
    'nominations', 'operations', 'results', 'evaluations', 'history',
}

# تبويبات مساحة عمل الحدث — (المفتاح، التسمية، الأيقونة) وتُستخدم في الشريط والتصدير
EVENT_WORKSPACE_TABS = [
    ('overview', 'ملخص الحدث', 'eye'),
    ('groups', 'تجهيز التنفيذ', 'building'),
    ('nominations', 'الترشيحات', 'usercheck'),
    ('operations', 'متابعة التنفيذ', 'clipboard'),
    ('results', 'النتائج والشهادات', 'award'),
    ('evaluations', 'استبيانات التقييم', 'star'),
    ('costs', 'التكاليف', 'wallet'),
    ('history', 'السجل', 'clock'),
]

EVENT_TAB_LABELS = {key: label for key, label, _ in EVENT_WORKSPACE_TABS}

# أسماء تبويبات قديمة دُمجت في تبويبات أخرى
LEGACY_TAB_NAMES = {'attendance': 'operations'}

# EventEvaluationLink.audience حقل نصي بلا choices — التسميات معرّفة هنا للعرض
EVALUATION_AUDIENCE_LABELS = {'Trainee': 'المتدرب', 'Manager': 'المدير المباشر'}

# حد أقصى للصفوف في تصدير مساحة العمل — يحمي الاستجابة من بيانات ضخمة
WORKSPACE_EXPORT_LIMIT = 5000


# مرادفات محلية للمنسّق المشترك في core.pdf
_export_date = pdf_date
_export_time = pdf_time
_export_datetime = pdf_datetime


def _group_place(group):
    """موقع المجموعة كما يظهر في الجدول: المركز أو الجهة الخارجية + القاعة والعقد."""
    if group.center:
        place = group.center.name
    elif group.external_entity:
        place = group.external_entity.name
    else:
        place = '—'
    if group.hall:
        place += f' · {group.hall.name}'
    if group.contract:
        place += f' ({group.contract.contract_no})'
    return place

def _sync_plan_item_needs(item_id):
    if item_id:
        TrainingNeed.sync_execution_statuses(
            TrainingNeed.objects.filter(plan_links__plan_item_id=item_id).values_list('pk', flat=True))


def _record_event_state(event, actor_username, *, reason='', from_status=None, to_status=None):
    """تسجيل انتقال حالة الحدث — helper يُجمّع الاستدعاءات المتكررة في مكان واحد."""
    EventStateHistory.objects.create(
        event=event,
        from_status=from_status or '',
        to_status=to_status if to_status is not None else event.status,
        actor=actor_username,
        reason=reason,
    )


# الانتقالات القابلة للتراجع: (الحالة الحالية، الحالة السابقة) ← (التسمية، الصلاحية)
UNDO_RULES = {
    (Statuses.APPROVED, Statuses.DRAFT):
        ('العودة إلى إعداد الحدث', Caps.TRAINING_EVENTS),
    (Statuses.APPROVED, Statuses.RETURNED):
        ('العودة إلى تعديل الحدث', Caps.TRAINING_EVENTS),
    (Statuses.COMPLETED, Statuses.IN_PROGRESS):
        ('التراجع عن اعتماد النتائج', Caps.TRAINING_APPROVE),
    (Statuses.PENDING_APPROVAL, Statuses.DRAFT):
        ('التراجع عن الإرسال للاعتماد', Caps.TRAINING_EVENTS),
    (Statuses.PENDING_APPROVAL, Statuses.RETURNED):
        ('التراجع عن الإرسال للاعتماد', Caps.TRAINING_EVENTS),
    (Statuses.APPROVED, Statuses.PENDING_APPROVAL):
        ('التراجع عن الاعتماد', Caps.TRAINING_APPROVE),
    (Statuses.RETURNED, Statuses.PENDING_APPROVAL):
        ('التراجع عن الإرجاع للتعديل', Caps.TRAINING_APPROVE),
    (Statuses.OPEN_NOMINATION, Statuses.APPROVED):
        ('التراجع عن فتح الترشيحات', Caps.TRAINING_NOMINATIONS),
    (Statuses.CLOSED_NOMINATION, Statuses.OPEN_NOMINATION):
        ('التراجع عن إغلاق الترشيحات', Caps.TRAINING_NOMINATIONS),
    (Statuses.IN_PROGRESS, Statuses.CLOSED_NOMINATION):
        ('التراجع عن بدء التنفيذ', Caps.TRAINING_OPERATIONS),
    (Statuses.IN_PROGRESS, Statuses.PENDING_RESULTS):
        ('التراجع عن إرجاع النتائج', Caps.TRAINING_ASSESSMENT),
    (Statuses.IN_PROGRESS, Statuses.CLOSED):
        ('التراجع عن إعادة فتح الحدث', Caps.TRAINING_APPROVE),
    (Statuses.PENDING_RESULTS, Statuses.IN_PROGRESS):
        ('التراجع عن إرسال النتائج', Caps.TRAINING_ASSESSMENT),
    (Statuses.COMPLETED, Statuses.PENDING_RESULTS):
        ('التراجع عن اعتماد النتائج', Caps.TRAINING_APPROVE),
    (Statuses.CLOSED, Statuses.COMPLETED):
        ('التراجع عن إغلاق الحدث', Caps.TRAINING_APPROVE),
}


def event_execution_error(event):
    if event.certificates.filter(revoked=False).exists():
        return 'ألغِ الشهادات السارية من النتائج والشهادات أولًا.'
    if event.results.filter(approved=True).exists() or SapTransferLog.objects.filter(
            result__event=event, status__in=['Sent', 'Pending', 'Failed']).exists():
        return 'راجع اعتماد النتائج وحالة الترحيل قبل الرجوع.'
    if event.groups.filter(attendance_sheets__records__isnull=False).exists():
        return 'توجد تسجيلات حضور. راجع الحضور لكل يوم داخل تنسيق المجموعة.'
    if event.groups.filter(tests__scores__isnull=False).exists():
        return 'توجد درجات مسجلة. راجع اختبارات المجموعات قبل الرجوع.'
    if event.groups.filter(completion_report__isnull=False).exists():
        return 'يوجد تقرير إتمام للمجموعة. اسحبه من تنسيق المجموعة قبل الرجوع.'
    if EventSession.objects.filter(day__group__event=event).exclude(execution_status='Pending').exists():
        return 'راجع حالات الجلسات المسجلة في اليوم التدريبي قبل الرجوع.'
    if event.costs.filter(actual_cost__gt=0).exists():
        return 'توجد تكاليف فعلية مسجلة. راجع التكاليف قبل الرجوع.'
    return ''


def event_item_mutation_error(event, instance=None, *, deleting=False):
    if isinstance(instance, EventTargetUnit):
        return 'الوحدات وحصصها ناتجة عن المجموعات؛ عدّل توزيع المجموعة بدل تعديل الملخص.'
    if event.status in {Statuses.PENDING_RESULTS, Statuses.COMPLETED, Statuses.CLOSED, Statuses.CANCELLED}:
        return 'بيانات الحدث مقفلة في هذه المرحلة؛ تراجع عن المرحلة أولًا قبل التعديل.'
    if deleting and isinstance(instance, EventGroup) and (instance.status != Statuses.PLANNED or instance.nominations.exists() or instance.days.exists()):
        return 'أزل ارتباطات المجموعة وجدولها أولًا؛ لا يمكن حذف مجموعة لها بيانات تابعة أو بدأ تنفيذها.'
    if deleting and isinstance(instance, EventDay) and (instance.sessions.exists() or instance.attendance_sheets.exists()):
        return 'اليوم مرتبط بجلسات أو حضور؛ عالجها قبل الحذف.'
    if deleting and isinstance(instance, EventSession) and instance.execution_status != 'Pending':
        return 'لا يمكن حذف جلسة لها تنفيذ مسجل.'
    return ''


def event_undo_rule(event):
    """Replay the remaining path; an inverse transition consumes its forward step."""
    path = []
    for row in event.history.order_by('at', 'pk').values('from_status', 'to_status'):
        if row['from_status'] == row['to_status']:
            continue
        if path and (path[-1]['from_status'], path[-1]['to_status']) == (
                row['to_status'], row['from_status']):
            path.pop()
        else:
            path.append(row)
    latest = path[-1] if path else None
    if not latest or latest['to_status'] != event.status:
        return None
    rule = UNDO_RULES.get((event.status, latest['from_status']))
    if not rule:
        return None
    return {'target': latest['from_status'], 'label': rule[0], 'capability': rule[1],
            'target_label': dict(EVENT_STATUS_CHOICES).get(latest['from_status'],
                                                             latest['from_status'])}


def _update_nomination_status(nomination, new_status, *, actor, event, request=None):
    """تحديث حالة الترشيح وتسجيل audit — يُزيل التكرار في _nomination_ops."""
    ACTION_LABELS = {
        'Confirmed': ('NominationConfirmed', 'تم تأكيد الترشيح.'),
        'Waitlist':  ('NominationWaitlisted', 'تم نقل المرشح إلى قائمة الانتظار.'),
        'Cancelled': ('NominationCancelled', 'تم إلغاء الترشيح.'),
    }
    action_key, success_msg = ACTION_LABELS[new_status]
    nomination.status = new_status
    nomination.is_waitlist = (new_status == 'Waitlist')
    nomination.confirmed_at = timezone.now() if new_status == 'Confirmed' else None
    nomination.save(update_fields=['status', 'is_waitlist', 'confirmed_at'])
    if new_status == 'Cancelled':
        purge_nomination_outcomes(nomination)
        employee_user = User.objects.filter(
            employee_file_number=nomination.employee_file_number).first()
        if employee_user:
            notify(employee_user, f'إلغاء ترشيح: {event.name}',
                   f'{event.code} · {nomination.group.name}',
                   reverse('training:my_nominations'), category='Warning', module='training',
                   subject_type='Nomination', subject_id=nomination.pk)
    audit(actor=actor, action=action_key, module='training', entity='Nomination',
          entity_id=nomination.pk,
          details=f'{event.code}: {nomination.employee_name}', request=request,
          **({'severity': 'warning'} if new_status == 'Cancelled' else {}))
    if request:
        messages.success(request, success_msg)


EVENT_ITEM_TYPES = {
    'group': {
        'model': EventGroup, 'label': 'المجموعة', 'tab': 'groups',
        'capabilities': (Caps.TRAINING_EVENTS,), 'select_related': (),
        'fields': ['name', 'start_date', 'end_date', 'capacity', 'center', 'hall',
                   'external_entity', 'contract', 'external_location', 'notes'],
    },
    'day': {
        'model': EventDay, 'label': 'اليوم التدريبي', 'tab': 'schedule',
        'capabilities': (Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS), 'select_related': ('group',),
        'fields': ['group', 'date', 'title', 'notes'],
    },
    'session': {
        'model': EventSession, 'label': 'الجلسة', 'tab': 'schedule',
        'capabilities': (Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS), 'select_related': ('day__group',),
        'fields': ['day', 'activity_type', 'title', 'start_time', 'end_time', 'trainer', 'material',
                   'material_version', 'counts_as_training', 'execution_status', 'actual_start_time',
                   'actual_end_time', 'rescheduled_date', 'unexecuted_reason', 'notes'],
    },
    'trainer': {
        'model': GroupTrainer, 'label': 'المدرب', 'tab': 'team',
        'capabilities': (Caps.TRAINING_NOMINATIONS, Caps.TRAINING_OPERATIONS), 'select_related': ('group',),
        'fields': ['group', 'trainer', 'trainer_file_number', 'trainer_name', 'assignment_type',
                   'confirmation_status', 'notes'],
    },
    'coordinator': {
        'model': GroupCoordinator, 'label': 'المنسق', 'tab': 'team',
        'capabilities': (Caps.TRAINING_NOMINATIONS, Caps.TRAINING_OPERATIONS), 'select_related': ('group',),
        'fields': ['group', 'coordinator', 'coordinator_file_number', 'name', 'role',
                   'from_date', 'to_date', 'notes'],
    },
    'equipment': {
        'model': GroupEquipment, 'label': 'التجهيز', 'tab': 'resources',
        'capabilities': (Caps.TRAINING_OPERATIONS,), 'select_related': ('group',),
        'fields': ['group', 'equipment_type', 'required_qty', 'supply_source', 'supply_center',
                   'status', 'responsible_file_number', 'responsible_name', 'notes'],
    },
    'material': {
        'model': GroupMaterial, 'label': 'المادة العلمية', 'tab': 'resources',
        'capabilities': (Caps.TRAINING_OPERATIONS,), 'select_related': ('group',),
        'fields': ['group', 'material', 'material_version', 'access_level', 'notes'],
    },
    'target': {
        'model': EventTargetUnit, 'label': 'الوحدة المستهدفة', 'tab': 'groups',
        'capabilities': (Caps.TRAINING_EVENTS, Caps.TRAINING_NOMINATIONS), 'select_related': (),
        'fields': ['org_unit_code', 'org_unit_name', 'include_sub_units', 'required_count',
                   'last_nomination_date', 'jobs', 'groups', 'notes'],
    },
    'cost': {
        'model': EventCost, 'label': 'التكلفة', 'tab': 'costs',
        'capabilities': (Caps.TRAINING_EVENTS, Caps.TRAINING_REWARDS), 'select_related': ('group',),
        'fields': ['group', 'cost_item', 'charge_entity', 'quantity', 'unit_cost', 'estimated_total',
                   'actual_cost', 'currency', 'contract', 'reference_no', 'attachment', 'notes'],
    },
}


def event_item_spec(item_type):
    spec = EVENT_ITEM_TYPES.get(item_type)
    if spec is None:
        raise Http404('نوع عنصر الحدث غير معروف.')
    return spec


def event_item_event_id(instance):
    if isinstance(instance, EventSession):
        return instance.day.group.event_id
    if isinstance(instance, (EventDay, GroupTrainer, GroupCoordinator, GroupEquipment, GroupMaterial)):
        return instance.group.event_id
    return instance.event_id


def _group_clean(event):
    """تحقق المجموعة — نفس ValidateGroupAsync في الخادم الأصلي:
    نوع التنفيذ وطريقته موروثان من الحدث، والمركز/القاعة أو الجهة/الأمر
    يُفرضان حسب نوع الحدث، مع فحص السعة والتعارض والحصص المتعاقد عليها."""

    def clean(form, data):
        delivery = event.delivery_type
        if event.status not in {Statuses.DRAFT, Statuses.RETURNED, Statuses.PENDING_APPROVAL,
                                Statuses.APPROVED, Statuses.OPEN_NOMINATION}:
            form.add_error(None, 'أعد فتح مرحلة جمع الترشيحات قبل تغيير المجموعات وحصصها.')
        data['delivery_type'] = delivery
        data['delivery_mode'] = event.delivery_mode or NameOf.IN_PERSON
        cap_field = 'capacity' if 'capacity' in form.fields else None
        capacity = data.get('capacity') or 0
        previous_capacity = getattr(form.instance, 'capacity', 0) or 0
        if getattr(form, 'unit_options', {}):
            # السعة = مجموع توزيع الوحدات — تُشتق تلقائيًا ولا تُدخل يدويًا
            capacity = sum(data.get('unit_count_' + code) or 0
                           for code in form.unit_options)
            form.instance.capacity = capacity
        start = data.get('start_date')
        end = data.get('end_date')
        instance = form.instance
        _validate_group_units(form, data)
        if start and start < event.start_date:
            form.add_error('start_date',
                           f'تاريخ بداية المجموعة لا يسبق بداية الحدث ({event.start_date:%d/%m/%Y}).')
        if end and end > event.end_date:
            form.add_error('end_date',
                           f'تاريخ نهاية المجموعة لا يتجاوز نهاية الحدث ({event.end_date:%d/%m/%Y}).')

        if capacity <= 0:
            if cap_field is None:
                form.add_error(None, 'مجموع توزيع الوحدات يجب أن يكون أكبر من صفر.')
            else:
                form.add_error(cap_field, 'السعة المحددة مطلوبة.')
        others = EventGroup.objects.filter(event=event).exclude(status=Statuses.CANCELLED)
        if instance.pk:
            others = others.exclude(pk=instance.pk)
        used_capacity = others.aggregate(total=Sum('capacity'))['total'] or 0
        target = event.target_count or 0
        if used_capacity + capacity > target:
            form.add_error(
                cap_field,
                f'مجموع سعات المجموعات يتجاوز العدد المستهدف للحدث ({target})؛ '
                f'المتبقي {max(0, target - used_capacity)}')

        if event.plan_item_id and event.plan_item.source_type == 'CentralInitiative':
            item = event.plan_item
            used_groups = (EventGroup.objects.filter(event__plan_item=item)
                           .exclude(status=Statuses.CANCELLED)
                           .exclude(event__status=Statuses.CANCELLED))
            if instance.pk:
                used_groups = used_groups.exclude(pk=instance.pk)
            count = used_groups.count()
            limit = item.groups_count or 0
            if count + 1 > limit:
                form.add_error(
                    None,
                    f'تجاوزت مجموعات بند الخطة العدد المخطط ({limit})؛ '
                    f'المتبقي {max(0, limit - count)}')

        if delivery != NameOf.EXTERNAL:
            data['external_entity'] = None
            data['contract'] = None
            center = data.get('center')
            hall = data.get('hall')
            if center is None:
                form.add_error('center', 'مركز التدريب مطلوب للتدريب الداخلي.')
            if data.get('delivery_mode') == NameOf.ONLINE:
                data['hall'] = None
                hall = None
            elif hall is None:
                form.add_error('hall', 'القاعة مطلوبة للتدريب الحضوري.')
            else:
                if center is not None and hall.center_id != center.pk:
                    form.add_error('hall', 'القاعة لا تتبع المركز المحدد.')
                if capacity and capacity > hall.capacity:
                    form.add_error(cap_field,
                                   f'سعة المجموعة تتجاوز سعة القاعة المتاحة ({hall.capacity}).')
                if start and end:
                    clash = (EventGroup.objects
                             .filter(hall=hall, start_date__lte=end, end_date__gte=start)
                             .exclude(status=Statuses.CANCELLED)
                             .exclude(event__status=Statuses.CANCELLED))
                    if instance.pk:
                        clash = clash.exclude(pk=instance.pk)
                    if clash.exists():
                        form.add_error('hall', 'القاعة غير متاحة؛ يوجد تعارض في المواعيد.')
            return

        data['center'] = None
        data['hall'] = None
        entity = data.get('external_entity')
        contract = data.get('contract')
        if entity is None and contract is not None:
            entity = contract.external_entity
            data['external_entity'] = entity
        if entity is None:
            form.add_error('contract', 'اختر أمر إسناد سارياً لتحديد الجهة الخارجية.')
            return
        if contract is None:
            form.add_error('contract', 'أمر الإسناد مطلوب للتدريب الخارجي.')
            return
        if contract.status != Statuses.ACTIVE:
            form.add_error('contract', 'أمر الإسناد غير ساري.')
            return
        link = ContractProgram.objects.filter(contract=contract, program=event.program).first()
        if link is None:
            form.add_error('contract', 'أمر الإسناد لا يغطي برنامج الحدث.')
            return
        if contract.external_entity_id != entity.pk:
            form.add_error('contract', 'أمر الإسناد لا يتبع الجهة الخارجية المحددة.')
            return
        if contract.start_date and start and contract.start_date > start:
            form.add_error('contract', f'أمر الإسناد لا يسري قبل {contract.start_date:%d/%m/%Y}.')
        if contract.end_date and end and contract.end_date < end:
            form.add_error('contract', f'أمر الإسناد ينتهي في {contract.end_date:%d/%m/%Y} قبل نهاية المجموعة.')
        used_capacity, used_groups = _usage_map().get((contract.pk, event.program_id), (0, 0))
        if (isinstance(instance, EventGroup) and instance.contract_id == contract.pk
                and instance.status != Statuses.CANCELLED):
            used_capacity = max(0, used_capacity - previous_capacity)
            used_groups = max(0, used_groups - 1)
        remaining_capacity = link.contracted_count - used_capacity
        if capacity > remaining_capacity:
            form.add_error(cap_field, f'السعة تتجاوز المقاعد المتبقية في أمر الإسناد ({remaining_capacity}).')
        if link.groups_count - used_groups < 1:
            form.add_error('contract', 'لا توجد مجموعات متبقية في أمر الإسناد لهذا البرنامج.')

    return clean


def _group_unit_options(event, instance=None, data=None):
    """Limits come from allocated needs, or the event's explicit unit quotas."""
    targets = {row.org_unit_code: row for row in event.target_units.all()}
    limits = {}
    from_needs = event.plan_item_id and event.plan_item.source_type == 'Need'
    if from_needs:
        for link in event.plan_item.need_links.select_related('need').all():
            code = link.need.org_unit_code
            row = limits.setdefault(code, {'name': link.need.org_unit_name, 'cap': 0})
            row['cap'] += link.allocated_count
    else:
        limits = {code: {'name': target.org_unit_name, 'cap': event.target_count}
                  for code, target in targets.items()}
        codes = [key.removeprefix('unit_count_') for key in (data or {}) if key.startswith('unit_count_')]
        units = OrgUnit.objects.filter(is_active=True, code__in=codes)
        if event.plan_item_id:
            units = OrgUnit.objects.filter(Q(pk__in=units.values('pk')) | Q(plan_items=event.plan_item)).distinct()
        for unit in units:
            limits.setdefault(unit.code, {'name': unit.name, 'cap': event.target_count})
    allocations = GroupTargetAllocation.objects.exclude(group__status=Statuses.CANCELLED).exclude(
        group__event__status=Statuses.CANCELLED)
    allocations = allocations.filter(group__event=event)
    if instance and instance.pk:
        allocations = allocations.exclude(group=instance)
    used = dict(allocations.values('target_unit__org_unit_code').annotate(total=Sum('allocated_count'))
                .values_list('target_unit__org_unit_code', 'total'))
    if from_needs:
        reserved = (EventTargetUnit.objects.filter(event__plan_item_id=event.plan_item_id)
                    .exclude(event=event).exclude(event__status=Statuses.CANCELLED)
                    .values('org_unit_code').annotate(total=Sum('required_count')))
        for row in reserved:
            used[row['org_unit_code']] = used.get(row['org_unit_code'], 0) + row['total']
    current = dict(instance.unit_allocations.values_list('target_unit__org_unit_code', 'allocated_count')) if instance and instance.pk else {}
    for code, row in limits.items():
        row.update(code=code, remaining=max(0, row['cap'] - used.get(code, 0)),
                   current=current.get(code, 0), target=targets.get(code))
    return limits


def _validate_group_units(form, data):
    options = getattr(form, 'unit_options', {})
    counts = {code: data.get('unit_count_' + code) or 0 for code in options}
    if not any(counts.values()):
        form.add_error(None, 'اختر وحدة واحدة على الأقل وحدد عدد المستهدفين داخل المجموعة.')
    existing_targets = {row.org_unit_code: row for row in form.event.target_units.all()}
    projected = 0
    for code in options:
        target = existing_targets.get(code)
        others = target.group_allocations.exclude(group__status=Statuses.CANCELLED) if target else None
        if others is not None and form.instance.pk:
            others = others.exclude(group=form.instance)
        used = (others.aggregate(total=Sum('allocated_count'))['total'] or 0) if others is not None else 0
        if target:
            request_row = target.nomination_requests.filter(event=form.event).first()
            delegated = (request_row.delegates.filter(status='Active').aggregate(total=Sum('quota'))['total'] or 0) if request_row else 0
            confirmed = form.event.nominations.filter(target_unit=target, status='Confirmed').count()
            if delegated + confirmed > used + counts[code]:
                form.add_error('unit_count_' + code, 'الحصة الجديدة أقل من الترشيحات المؤكدة والحصص المفوضة؛ عالجها أولًا.')
        projected += used + counts[code]
    if projected > form.event.target_count:
        form.add_error(None, 'توزيع المجموعة يتجاوز حصص الوحدات المتاحة للحدث؛ راجع حصص الوحدات أولًا.')
    if form.instance.pk:
        for code, count in counts.items():
            used = form.instance.nominations.filter(target_unit__org_unit_code=code,
                                                    status__in=['Pending', 'Confirmed']).count()
            if count < used:
                form.add_error('unit_count_' + code, 'العدد أقل من الترشيحات القائمة لهذه الوحدة.')


def _save_group_units(form, group):
    item = group.event.plan_item
    jobs_by_unit = {}
    if item and item.source_type == 'Need':
        for code, job_id in item.need_links.filter(need__job_titles__isnull=False).values_list(
                'need__org_unit_code', 'need__job_titles'):
            jobs_by_unit.setdefault(code, set()).add(job_id)
    # الاختيارات اليدوية تخص البند كله إذا لم تحدد الاحتياجات وظائف.
    shared_jobs = list(item.jobs.values_list('pk', flat=True)) if item and not jobs_by_unit else []
    for code, row in getattr(form, 'unit_options', {}).items():
        count = form.cleaned_data.get('unit_count_' + code) or 0
        target = row['target']
        if not target and count:
            target = EventTargetUnit.objects.create(
                event=group.event, org_unit_code=code, org_unit_name=row['name'], required_count=count)
        if not target:
            continue
        if count:
            if item:
                target.jobs.set(jobs_by_unit.get(code, shared_jobs))
            GroupTargetAllocation.objects.update_or_create(group=group, target_unit=target,
                                                           defaults={'allocated_count': count})
        else:
            GroupTargetAllocation.objects.filter(group=group, target_unit=target).delete()
    sync_group_nomination_requests(group.event)


def sync_group_nomination_requests(event, *, reopen=False):
    """Group allocations own unit totals and requests; repeated saves do not resend notices."""
    for target in event.target_units.all():
        count = target.group_allocations.exclude(group__status=Statuses.CANCELLED).aggregate(
            total=Sum('allocated_count'))['total'] or 0
        target.required_count = count
        target.save(update_fields=['required_count'])
        row = NominationRequest.objects.filter(
            event=event, org_unit_code=target.org_unit_code).first()
        if row is not None and row.target_unit_id != target.pk:
            row.target_unit = target
        if not count:
            if row:
                row.requested_count = 0
                row.status = Statuses.CANCELLED
                row.close_reason = 'أزيل تخصيص الوحدة من المجموعات'
                row.save(update_fields=['requested_count', 'status', 'close_reason'])
                complete_notifications('NominationRequest', row.pk)
            continue
        changed = (row is None or row.requested_count != count or row.status == Statuses.CANCELLED
                   or (reopen and row.status == Statuses.CLOSED))
        if row is None:
            row = NominationRequest(event=event, target_unit=target, org_unit_code=target.org_unit_code)
        row.org_unit_name = target.org_unit_name
        row.requested_count = count
        row.deadline = target.last_nomination_date
        if changed and not reopen and event.status in {Statuses.CLOSED_NOMINATION, Statuses.IN_PROGRESS,
                                        Statuses.PENDING_RESULTS, Statuses.COMPLETED, Statuses.CLOSED}:
            row.status = Statuses.CLOSED
            changed = False
        elif changed:
            row.status = Statuses.OPEN
            row.completed_at = row.closed_at = None
            row.completed_by = row.closed_by = row.close_reason = ''
        unit = OrgUnit.objects.filter(code=target.org_unit_code).first()
        manager = User.objects.filter(is_active=True, employee_file_number=unit.manager_file_number).first() if unit and unit.manager_file_number else None
        if manager:
            changed = changed or row.manager_username != manager.username
            row.manager_username = manager.username
            row.manager_name = manager.full_name
            row.manager_file_number = unit.manager_file_number
        row.save()
        if changed and manager and row.status == Statuses.OPEN:
            complete_notifications('NominationRequest', row.pk,
                                   users=User.objects.exclude(pk=manager.pk))
            notify(manager, f'طلب ترشيحات: {event.name}',
                   f'حصة وحدتكم من المجموعات: {count} مقعد.',
                   reverse('training:nomination_detail', args=[row.pk]), category='Action',
                   module='training', subject_type='NominationRequest', subject_id=row.pk,
                   required_action='ترشيح العاملين وفق حصة المجموعة',
                   aggregate_key=f'nomination-request:{row.pk}',
                   template_code='EVENT_OPEN_NOMINATION',
                   context={'event_name': event.name, 'count': count, 'deadline': row.deadline or 'غير محدد'})


def _lock_group_context(event):
    if event.plan_item_id:
        TrainingPlanItem.objects.select_for_update().get(pk=event.plan_item_id)
    # Serialize shared contract quotas, including groups from different events.
    if event.delivery_type == NameOf.EXTERNAL:
        list(Contract.objects.select_for_update().filter(
            contract_programs__program_id=event.program_id).order_by('pk').values_list('pk', flat=True))
    return TrainingEvent.objects.select_for_update().get(pk=event.pk)


def _target_unit_clean(form, data):
    """الوحدة المستهدفة تُختار من هيكل SAP — يُشتق اسمها من الدليل المحلي المعتمد."""
    code = (data.get('org_unit_code') or '').strip()
    unit = OrgUnit.objects.filter(code=code, is_active=True).first()
    if unit is None:
        form.add_error('org_unit_code', 'الوحدة غير موجودة؛ اخترها من الهيكل التنظيمي في SAP.')
        return
    data['org_unit_code'] = unit.code
    data['org_unit_name'] = unit.name
    event = form.event
    count = data.get('required_count') or 0
    others = event.target_units.exclude(pk=form.instance.pk)
    if count <= 0 or count + (others.aggregate(total=Sum('required_count'))['total'] or 0) > event.target_count:
        form.add_error('required_count', 'حصص الوحدات يجب أن تكون موجبة وألا تتجاوز مستهدف الحدث.')
    if event.plan_item_id and event.plan_item.source_type == 'Need':
        cap = event.plan_item.need_links.filter(need__org_unit_code=unit.code).aggregate(
            total=Sum('allocated_count'))['total'] or 0
        reserved = EventTargetUnit.objects.filter(event__plan_item_id=event.plan_item_id,
                                                  org_unit_code=unit.code).exclude(event=event).exclude(
            event__status=Statuses.CANCELLED).aggregate(total=Sum('required_count'))['total'] or 0
        if not cap or count + reserved > cap:
            form.add_error('required_count', 'الوحدة أو حصتها تتجاوز تخصيص الاحتياجات المرتبطة ببند الخطة.')
    if form.instance.pk:
        allocated = form.instance.group_allocations.exclude(group__status=Statuses.CANCELLED).aggregate(
            total=Sum('allocated_count'))['total'] or 0
        if count < allocated:
            form.add_error('required_count', 'الحصة أقل من العدد الموزع بالفعل على المجموعات.')
        if unit.code != form.instance.org_unit_code and form.instance.group_allocations.exists():
            form.add_error('org_unit_code', 'لا يمكن تغيير وحدة لها توزيع على مجموعات.')


def _material_version_clean(form, data):
    """إصدار المادة يجب أن يتبع المادة المحددة، ويُشتق تلقائيًا عند تركه فارغًا."""
    material = data.get('material')
    version = data.get('material_version')
    if material is not None and version is not None and version.material_id != material.pk:
        form.add_error('material_version', 'الإصدار المحدد لا يتبع المادة العلمية المختارة.')
        return
    if material is not None and 'material_version' in form.fields and not version:
        latest = material.versions.filter(status=Statuses.APPROVED).order_by('-issue_date', '-pk').first()
        if latest is not None:
            data['material_version'] = latest


def _day_session_rows(post):
    """صفوف الجلسات المرسلة من محرر الجلسات داخل نموذج اليوم — أسماء sess_N_حقل.

    يعيد (rows, errors): القيم الزمنية غير الصالحة تُجمع كأخطاء بدل رفع استثناء.
    """
    grouped = {}
    for key in post:
        match = re.fullmatch(r'sess_(\d+)_(\w+)', key)
        if match:
            grouped.setdefault(int(match.group(1)), {})[match.group(2)] = post.get(key)
    rows, errors = [], []
    for index in sorted(grouped):
        raw = grouped[index]
        title = (raw.get('title') or '').strip()
        if not title:
            continue
        raw_start, raw_end = raw.get('start') or '', raw.get('end') or ''
        try:
            start_time = parse_time(raw_start) if raw_start else None
            end_time = parse_time(raw_end) if raw_end else None
        except (ValueError, TypeError):
            start_time = end_time = None
        if (raw_start and start_time is None) or (raw_end and end_time is None):
            errors.append(f'الجلسة {index}: وقت البداية أو النهاية غير صحيح.')
            continue
        rows.append({
            'activity_type': raw.get('activity') or 'Lecture',
            'title': title[:200],
            'start_time': start_time,
            'end_time': end_time,
            'trainer_id': _pk_or_none(raw.get('trainer')),
            'material_id': _pk_or_none(raw.get('material')),
            'counts_as_training': raw.get('counts') == '1',
        })
    return rows, errors


def _pk_or_none(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _day_session_errors(rows, day_date):
    """تحقق صفوف الجلسات — نفس قاعدة _session_clean: ترتيب الوقت وتعارض المدرب."""
    errors = []
    taken = []
    for position, row in enumerate(rows, start=1):
        start, end = row['start_time'], row['end_time']
        label = f'الجلسة {position} «{row["title"]}»'
        if start and end and end <= start:
            errors.append(f'{label}: وقت النهاية يجب أن يكون بعد البداية.')
            continue
        if not (row['trainer_id'] and start and end):
            continue
        if any(item[0] == row['trainer_id'] and item[1] < end and item[2] > start
               for item in taken):
            errors.append(f'{label}: المدرب لديه جلسة متعارضة في نفس اليوم والتوقيت.')
            continue
        taken.append((row['trainer_id'], start, end))
        clash = (EventSession.objects
                 .filter(trainer_id=row['trainer_id'], day__date=day_date,
                         start_time__lt=end, end_time__gt=start)
                 .exists())
        if clash:
            errors.append(f'{label}: المدرب لديه جلسة مسجلة متعارضة في نفس اليوم والتوقيت.')
    return errors


def _create_day_sessions(day, rows):
    """ينشئ جلسات اليوم من الصفوف المرسلة — الصفوف بلا عنوان تُتجاهل مسبقًا."""
    trainers = {t.pk: t for t in Trainer.objects.filter(
        pk__in={r['trainer_id'] for r in rows if r['trainer_id']})}
    materials = {m.pk: m for m in ScientificMaterial.objects.filter(
        pk__in={r['material_id'] for r in rows if r['material_id']})}
    for row in rows:
        EventSession.objects.create(
            day=day,
            activity_type=row['activity_type'],
            title=row['title'],
            start_time=row['start_time'],
            end_time=row['end_time'],
            trainer=trainers.get(row['trainer_id']),
            material=materials.get(row['material_id']),
            counts_as_training=row['counts_as_training'],
        )


def _session_clean(form, data):
    """تحقق توقيت الجلسة وعدم تعارض المدرب مع جلسة أخرى في نفس اليوم."""
    _material_version_clean(form, data)
    start = data.get('start_time')
    end = data.get('end_time')
    if start and end and end <= start:
        form.add_error('end_time', 'وقت النهاية يجب أن يكون بعد وقت البداية.')
        return
    trainer = data.get('trainer')
    day = data.get('day') or getattr(form.instance, 'day', None)
    if not (trainer and day and start and end):
        return
    clash = (EventSession.objects
             .filter(trainer=trainer, day__date=day.date,
                     start_time__lt=end, end_time__gt=start))
    if form.instance.pk:
        clash = clash.exclude(pk=form.instance.pk)
    if clash.exists():
        form.add_error('trainer', 'المدرب لديه جلسة متعارضة في نفس اليوم والتوقيت.')


def _trainer_assignment_clean(form, data):
    """منع تعيين مدرب على جلسات متعارضة التوقيت في مجموعات الحدث."""
    trainer = data.get('trainer')
    group = data.get('group') or getattr(form.instance, 'group', None)
    if trainer is None or group is None:
        return
    for day in group.days.all():
        for session in day.sessions.filter(
                trainer=trainer, start_time__isnull=False, end_time__isnull=False):
            clash = (EventSession.objects
                     .filter(trainer=trainer, day__date=day.date,
                             start_time__lt=session.end_time, end_time__gt=session.start_time)
                     .exclude(pk=session.pk))
            if clash.exists():
                form.add_error(
                    'trainer',
                    f'المدرب لديه جلسة متعارضة يوم {day.date:%d/%m/%Y} '
                    f'({session.start_time:%H:%M}–{session.end_time:%H:%M}).')
                return


def _group_equipment_clean(form, data):
    """تجهيز المجموعة: كمية مطلوبة موجبة ونوع واحد فقط لكل مجموعة."""
    if (data.get('required_qty') or 0) <= 0:
        form.add_error('required_qty', 'الكمية المطلوبة يجب أن تكون أكبر من صفر.')
        return
    group = data.get('group') or getattr(form.instance, 'group', None)
    equipment_type = data.get('equipment_type')
    if group is None or equipment_type is None:
        return
    duplicate = GroupEquipment.objects.filter(group=group, equipment_type=equipment_type)
    if form.instance.pk:
        duplicate = duplicate.exclude(pk=form.instance.pk)
    if duplicate.exists():
        form.add_error('equipment_type', 'نوع التجهيز مسجل بالفعل لهذه المجموعة.')
        return
    supply_source = data.get('supply_source')
    supply_center = data.get('supply_center')
    if supply_source == 'OtherCenter' and supply_center is None:
        form.add_error('supply_center', 'حدد مركز التوفير عند اختيار «مركز آخر».')
    elif supply_source != 'OtherCenter':
        data['supply_center'] = None


def available_equipment_qty(group, equipment_type_id):
    """الكمية المتاحة من مخزون المركز — نفس منطق الخادم الأصلي:
    التنفيذ الداخلي فقط، ويُحتسب ما يخص قاعة المجموعة plus المشترك بالمركز
    بحالة «متاح»، من الكمية الصالحة للاستخدام."""
    if group is None or not group.center_id or group.delivery_type != NameOf.INTERNAL:
        return 0
    total = (CenterEquipment.objects
             .filter(center_id=group.center_id, equipment_type_id=equipment_type_id,
                     status=Statuses.AVAILABLE)
             .filter(Q(hall_id=group.hall_id) | Q(placement_type=NameOf.SHARED))
             .aggregate(total=Sum('usable_qty'))['total'])
    return total or 0


def _hours_group_for(instance):
    """المجموعة التي يتبعها عنصر مؤثر في ساعات المدربين/المنسقين."""
    if isinstance(instance, EventSession):
        return instance.day.group if instance.day_id else None
    if isinstance(instance, (EventDay, GroupTrainer, GroupCoordinator)):
        return instance.group
    return None


def scoped_item_form(event, spec, *, data=None, files=None, instance=None):
    if spec['model'] is EventGroup:
        extra_clean = _group_clean(event)
    elif spec['model'] is EventTargetUnit:
        extra_clean = _target_unit_clean
    elif spec['model'] is EventSession:
        extra_clean = _session_clean
    elif spec['model'] is GroupTrainer:
        extra_clean = _trainer_assignment_clean
    elif spec['model'] is GroupEquipment:
        extra_clean = _group_equipment_clean
    elif spec['model'] is GroupMaterial:
        extra_clean = _material_version_clean
    else:
        extra_clean = None
    form = build_model_form(spec['model'], spec['fields'], extra_clean=extra_clean)(data, files, instance=instance)
    form.event = event
    if spec['model'] is GroupTrainer:
        for field_name in ('assignment_type', 'trainer_file_number', 'trainer_name'):
            form.fields.pop(field_name, None)
        form.fields['trainer'].required = True
        form.fields['trainer'].queryset = Trainer.objects.filter(status=Statuses.ACCREDITED)
        form.fields['trainer'].label_from_instance = lambda trainer: f'{trainer.full_name} — {trainer.get_trainer_type_display()}'
        form.fields['trainer'].help_text = 'نوع المدرب معروض من تعريفه الأساسي ويُحفظ تلقائيًا مع الإسناد.'
    if spec['model'] is EventTargetUnit:
        form.fields['org_unit_name'].required = False
        form.fields.pop('groups', None)
    if spec['model'] is EventGroup:
        form.unit_options = _group_unit_options(event, instance, data)
        form.is_group_form = True
        form.available_group_units = (OrgUnit.objects.filter(is_active=True).order_by('name')
            if not (event.plan_item_id and event.plan_item.source_type == 'Need') else [])
        for code, row in form.unit_options.items():
            form.fields['unit_count_' + code] = forms.IntegerField(
                label=row['name'], required=False, min_value=0, max_value=row['remaining'],
                initial=row['current'], help_text=f"المتاح من حصة الوحدة: {row['remaining']}",
                widget=forms.NumberInput(attrs={'class': 'input', 'min': 0, 'max': row['remaining'],
                                                'data-group-unit-count': ''}))
        form.unit_fields = [form['unit_count_' + code] for code in form.unit_options]
        for name, label in (('center', 'المركز'), ('hall', 'القاعة')):
            if name in form.fields:
                form.fields[name].label = label
        form.fields['notes'].widget.attrs['rows'] = 3
        others = event.groups.exclude(status=Statuses.CANCELLED)
        if instance and instance.pk:
            others = others.exclude(pk=instance.pk)
        remaining = max(0, event.target_count - (others.aggregate(total=Sum('capacity'))['total'] or 0))
        if form.unit_options:
            # السعة تُشتق من مجموع توزيع الوحدات — ليست إدخالًا يدويًا
            form.fields.pop('capacity')
        else:
            form.fields['capacity'].widget.attrs.update(min=1, max=remaining)
            form.fields['capacity'].help_text = (
                f'المتاح من مستهدف الحدث: {remaining}. '
                'حدّد الوحدات وحصصها من تبويب الوحدات قبل إرسال الحدث للاعتماد.')
        for name in ('start_date', 'end_date'):
            form.fields[name].widget.attrs.update(min=event.start_date.isoformat(), max=event.end_date.isoformat())
            if not instance:
                form.initial[name] = getattr(event, name)
        form.fields['contract'].queryset = (Contract.objects
            .filter(status=Statuses.ACTIVE, contract_programs__program=event.program)
            .select_related('external_entity').distinct().order_by('contract_no'))
        form.fields['external_entity'].queryset = (ExternalEntity.objects
            .filter(contracts__status=Statuses.ACTIVE,
                    contracts__contract_programs__program=event.program)
            .distinct().order_by('name'))
        # إخفاء الحقول التي لا يخصّها نوع/طريقة تنفيذ الحدث — لا تظهر للمستخدم أصلًا
        if event.delivery_type == NameOf.EXTERNAL:
            irrelevant = ('center', 'hall')
        else:
            irrelevant = ['external_entity', 'contract', 'external_location']
            if event.delivery_mode == NameOf.ONLINE:
                irrelevant.append('hall')
            irrelevant = tuple(irrelevant)
        for name in irrelevant:
            form.fields.pop(name, None)
        if event.delivery_type == NameOf.EXTERNAL:
            form.fields.pop('external_entity', None)
            form.fields['contract'].required = True
            form.fields['contract'].label = 'أمر الإسناد الساري'
            form.fields['contract'].label_from_instance = lambda obj: f'{obj.contract_no} — {obj.external_entity.name}'
            form.fields['contract'].help_text = 'يجب أن يغطي البرنامج وفترة المجموعة، وبحدود المقاعد والمجموعات المتبقية.'
        contracts, _ = _group_contract_options(event) if event.delivery_type == NameOf.EXTERNAL else ([], [])
        if instance and instance.status != Statuses.CANCELLED:
            for contract in contracts:
                if contract['id'] == instance.contract_id:
                    contract['remaining_capacity'] += instance.capacity
                    contract['remaining_groups'] += 1
        halls = {}
        if 'hall' in form.fields:
            form.fields['hall'].queryset = Hall.objects.filter(status=Statuses.AVAILABLE).select_related('center')
            halls = {str(h.pk): {'center': str(h.center_id), 'capacity': h.capacity}
                     for h in form.fields['hall'].queryset}
        group_context = json.dumps({
            'remaining': remaining, 'contracts': {str(row['id']): row for row in contracts},
            'halls': halls, 'start': event.start_date.isoformat(), 'end': event.end_date.isoformat(),
        }, ensure_ascii=False)
        context_host = form.fields.get('capacity')
        if context_host is None and form.unit_fields:
            context_host = form.unit_fields[0].field
        if context_host is not None:
            context_host.widget.attrs['data-group-context'] = group_context
    groups = EventGroup.objects.filter(event=event)
    if 'group' in form.fields:
        form.fields['group'].queryset = groups
    if 'groups' in form.fields:
        form.fields['groups'].queryset = groups
    if 'day' in form.fields:
        form.fields['day'].queryset = EventDay.objects.filter(group__event=event)
    for optional in ('status', 'confirmation_status', 'counts_as_training', 'execution_status'):
        if optional in form.fields:
            form.fields[optional].required = False
    return form


def attach_item_defaults(instance, event):
    if isinstance(instance, (EventGroup, EventCost, EventTargetUnit)):
        instance.event = event
    if isinstance(instance, EventGroup):
        # نوع التنفيذ وطريقته موروثان من الحدث — لا يختارهما المستخدم (مثل الخادم الأصلي)
        instance.delivery_type = event.delivery_type
        instance.delivery_mode = event.delivery_mode or NameOf.IN_PERSON
        # مسح الحقول غير المنطبقة حتى لا تبقى قيم قديمة في السجل
        if instance.delivery_type == NameOf.EXTERNAL:
            instance.center = None
            instance.hall = None
            if instance.contract_id:
                instance.external_entity = instance.contract.external_entity
        else:
            instance.external_entity = None
            instance.contract = None
            instance.external_location = ''
            if instance.delivery_mode == NameOf.ONLINE:
                instance.hall = None
    if isinstance(instance, GroupTrainer) and instance.trainer:
        instance.trainer_file_number = instance.trainer.file_number
        instance.trainer_name = instance.trainer.full_name
        instance.assignment_type = instance.trainer.trainer_type
    if isinstance(instance, GroupCoordinator) and instance.coordinator:
        instance.coordinator_file_number = instance.coordinator.file_number
        instance.name = instance.coordinator.full_name
    if isinstance(instance, GroupEquipment) and instance.group_id and instance.equipment_type_id:
        instance.available_qty = available_equipment_qty(instance.group, instance.equipment_type_id)


class TrainingDashboardView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/dashboard.html'

    def get_context_data(self, **kwargs):
        user = self.request.user
        events = scoped_events(user)
        codes = scope_codes(user)
        needs = TrainingNeed.objects.all()
        plans = scoped_plans(user)
        nominations = Nomination.objects.all()
        results = TrainingResult.objects.all()
        certificates = Certificate.objects.all()
        costs = EventCost.objects.all()
        if codes is not None:
            needs = needs.filter(org_unit_code__in=codes) if codes else needs.none()
            nominations = nominations.filter(org_unit_code__in=codes) if codes else nominations.none()
            results = results.filter(org_unit_code__in=codes) if codes else results.none()
            certificates = certificates.filter(event__in=events) if codes else certificates.none()
            costs = costs.filter(event__in=events)

        # حساب جميع إحصاءات الأحداث بـ annotate بدل queries منفصلة
        event_stats = events.aggregate(
            total=Count('id', distinct=True),
            open_count=Count(
                'id',
                filter=Q(status__in=[
                    Statuses.OPEN_NOMINATION, Statuses.CLOSED_NOMINATION, Statuses.IN_PROGRESS,
                ]),
                distinct=True,
            ),
        )
        program_stats = TrainingProgram.objects.aggregate(
            total=Count('id'),
            active=Count('id', filter=Q(status=Statuses.APPROVED)),
        )
        need_stats = needs.aggregate(
            total=Count('id'),
            pending=Count('id', filter=Q(status__in=[
                Statuses.NEED_SENT, Statuses.NEED_PENDING_REVIEW,
                Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY,
            ])),
        )
        plan_stats = plans.aggregate(
            total=Count('id'),
            approved=Count('id', filter=Q(status=Statuses.APPROVED)),
        )
        nomination_stats = nominations.aggregate(
            total=Count('id'),
            confirmed=Count('id', filter=Q(status='Confirmed')),
        )
        result_stats = results.aggregate(
            total=Count('id'),
            passed=Count('id', filter=Q(status='Passed', approved=True)),
        )

        context = super().get_context_data(**kwargs)
        context.update(
            page_title='لوحة التدريب',
            page_subtitle='مؤشرات البرامج والخطط والأحداث والترشيحات والنتائج',
            page_icon='chart',
            stats={
                'programs': program_stats['total'],
                'active_programs': program_stats['active'],
                'events': event_stats['total'],
                'open_events': event_stats['open_count'],
                'needs': need_stats['total'],
                'needs_pending': need_stats['pending'],
                'plans': plan_stats['total'],
                'approved_plans': plan_stats['approved'],
                'nominations': nomination_stats['total'],
                'confirmed': nomination_stats['confirmed'],
                'results': result_stats['total'],
                'passed': result_stats['passed'],
                'certificates': certificates.filter(revoked=False).count(),
                'cost': costs.aggregate(total=Sum('actual_cost'))['total'] or 0,
            },
            upcoming=events.filter(
                start_date__gte=timezone.localdate(),
            ).select_related('program').order_by('start_date')[:6],
            recent=events.select_related('program').order_by('-created_at')[:6],
            plan_rows=plans.order_by('-year')[:6],
            status_counts=[
                {'status': dict(EVENT_STATUS_CHOICES).get(row['status'], row['status']), 'total': row['total']}
                for row in events.values('status').annotate(total=Count('id')).order_by('-total')
            ],
            top_programs=TrainingProgram.objects.annotate(
                event_count=Count('events', distinct=True),
                nomination_count=Count('events__nominations', distinct=True),
            ).order_by('-event_count')[:6],
        )
        return context


def _records_events(user):
    return scoped_events(user).select_related('program')


def _records_needs(user):
    queryset = TrainingNeed.objects.select_related('cycle')
    codes = scope_codes(user)
    if codes is None:
        return queryset
    return queryset.filter(org_unit_code__in=codes) if codes else queryset.none()


def _records_plans(user):
    return scoped_plans(user)


def _records_nominations(user):
    queryset = Nomination.objects.select_related('event', 'group')
    codes = scope_codes(user)
    if codes is None:
        return queryset
    return queryset.filter(org_unit_code__in=codes) if codes else queryset.none()


def _status_tone(mapping):
    return lambda obj: mapping.get(obj.status, 'muted')


_STATUS_TONES = {
    'events': _status_tone({
        Statuses.DRAFT: 'muted', Statuses.PENDING_APPROVAL: 'warn', Statuses.APPROVED: 'info',
        Statuses.OPEN_NOMINATION: 'info', Statuses.CLOSED_NOMINATION: 'warn',
        Statuses.IN_PROGRESS: 'info', Statuses.COMPLETED: 'ok',
        Statuses.CANCELLED: 'danger', Statuses.CLOSED: 'muted',
    }),
    'needs': _status_tone({
        Statuses.DRAFT: 'muted', Statuses.NEED_SENT: 'info', Statuses.NEED_RETURNED: 'warn',
        Statuses.NEED_PENDING_REVIEW: 'info', Statuses.NEED_INQUIRY: 'warn',
        Statuses.NEED_PLANNED_EXECUTION: 'info',
        Statuses.NEED_CONVERTED: 'ok', Statuses.NEED_EXECUTED: 'ok',
        Statuses.APPROVED: 'ok', Statuses.CANCELLED: 'danger',
    }),
    'plans': _status_tone({
        Statuses.DRAFT: 'muted', Statuses.PENDING_APPROVAL: 'warn',
        Statuses.APPROVED: 'ok', Statuses.RETURNED: 'warn', Statuses.CANCELLED: 'danger',
    }),
    'nominations': _status_tone({
        'Pending': 'warn', 'Confirmed': 'ok', 'Waitlist': 'info',
        'Cancelled': 'danger', 'Apology': 'danger', 'Substituted': 'muted',
    }),
}


RECORD_DATASETS = {
    'events': {
        'title': 'الأحداث التدريبية', 'entity': 'TrainingEvent', 'date_field': 'start_date',
        'queryset': _records_events,
        'search': ['code', 'name', 'program__name'],
        'columns': [
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'الحدث', sort_field='name', sub=lambda o: o.program.name),
            Column('program', 'البرنامج', filter='select', filter_field='program_id', cast='int',
                   sort_field='program__name', export=lambda o: o.program.name),
            Column('delivery_type', 'نوع التدريب', filter='select', sort_field='delivery_type',
                   options=[{'value': value, 'label': label} for value, label in DELIVERY_TYPE_CHOICES],
                   export=lambda o: o.get_delivery_type_display()),
            Column('start_date', 'البداية', filter='none', align='end', sort_field='start_date',
                   export=lambda o: _export_date(o.start_date) if o.start_date else ''),
            Column('end_date', 'النهاية', filter='none', align='end', sort_field='end_date',
                   export=lambda o: _export_date(o.end_date) if o.end_date else ''),
            Column('target_count', 'المستهدف', filter='none', align='end', sort_field='target_count'),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   options=[{'value': value, 'label': label} for value, label in EVENT_STATUS_CHOICES],
                   export=lambda o: o.get_status_display(), tone=_STATUS_TONES['events']),
            Column('actions', '', filter='none', exportable=False),
        ],
    },
    'needs': {
        'title': 'الاحتياجات التدريبية', 'entity': 'TrainingNeed', 'date_field': 'timing_from',
        'queryset': _records_needs,
        'search': ['code', 'title', 'org_unit_name'],
        'columns': [
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('title', 'الاحتياج', sort_field='title', sub=lambda o: o.org_unit_name),
            Column('org_unit', 'الوحدة', filter='select', filter_field='org_unit_code',
                   sort_field='org_unit_name', export=lambda o: o.org_unit_name),
            Column('priority', 'الأولوية', filter='select', sort_field='priority',
                   options=[{'value': value, 'label': label} for value, label in PRIORITY_CHOICES],
                   export=lambda o: o.get_priority_display()),
            Column('target_count', 'المستهدف', filter='none', align='end', sort_field='target_count'),
            Column('timing_from', 'من', filter='none', align='end', sort_field='timing_from',
                   export=lambda o: _export_date(o.timing_from) if o.timing_from else ''),
            Column('timing_to', 'إلى', filter='none', align='end', sort_field='timing_to',
                   export=lambda o: _export_date(o.timing_to) if o.timing_to else ''),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   options=[{'value': value, 'label': label} for value, label in NEED_STATUS_CHOICES],
                   export=lambda o: o.get_status_display(), tone=_STATUS_TONES['needs']),
            Column('actions', '', filter='none', exportable=False),
        ],
    },
    'plans': {
        'title': 'الخطط التدريبية', 'entity': 'TrainingPlan', 'date_field': 'start_date',
        'queryset': _records_plans,
        'search': ['code', 'name'],
        'columns': [
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'الخطة', sort_field='name'),
            Column('year', 'السنة', filter='none', align='end', sort_field='year'),
            Column('start_date', 'البداية', filter='none', align='end', sort_field='start_date',
                   export=lambda o: _export_date(o.start_date) if o.start_date else ''),
            Column('end_date', 'النهاية', filter='none', align='end', sort_field='end_date',
                   export=lambda o: _export_date(o.end_date) if o.end_date else ''),
            Column('estimated_budget', 'الميزانية', filter='none', align='end', sort_field='estimated_budget',
                   export=lambda o: f'{o.estimated_budget:,.2f}' if o.estimated_budget is not None else ''),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   options=[{'value': value, 'label': label} for value, label in PLAN_STATUS_CHOICES],
                   export=lambda o: o.get_status_display(), tone=_STATUS_TONES['plans']),
            Column('actions', '', filter='none', exportable=False),
        ],
    },
    'nominations': {
        'title': 'الترشيحات', 'entity': 'Nomination', 'date_field': 'created_at',
        'queryset': _records_nominations,
        'search': ['employee_name', 'employee_file_number', 'event__code', 'event__name'],
        'columns': [
            Column('event', 'الحدث', sort_field='event__name',
                   export=lambda o: f'{o.event.code} — {o.event.name}'),
            Column('employee_name', 'الموظف', sort_field='employee_name',
                   sub=lambda o: o.employee_file_number),
            Column('org_unit', 'الوحدة', filter='select', filter_field='org_unit_code',
                   sort_field='org_unit_name', export=lambda o: o.org_unit_name),
            Column('group', 'المجموعة', filter='none', sort_field='group__name',
                   export=lambda o: o.group.name),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   options=[{'value': value, 'label': label} for value, label in NOMINATION_STATUS_CHOICES],
                   export=lambda o: o.get_status_display(), tone=_STATUS_TONES['nominations']),
            Column('created_at', 'التاريخ', filter='none', align='end', sort_field='created_at',
                   export=lambda o: pdf_datetime(o.created_at)),
            Column('actions', '', filter='none', exportable=False),
        ],
    },
}


class TrainingRecordsView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/records.html'
    context_object_name = 'objects'

    def get_dataset(self):
        value = self.request.GET.get('dataset', 'events')
        return value if value in RECORD_DATASETS else 'events'

    def dispatch(self, request, *args, **kwargs):
        self.dataset = self.get_dataset()
        spec = RECORD_DATASETS[self.dataset]
        self.table_columns = spec['columns']
        self.table_search_fields = spec['search']
        self.table_export_name = f"سجل-{spec['title']}"
        self.table_export_title = spec['title']
        self.table_audit_entity = spec['entity']
        return super().dispatch(request, *args, **kwargs)

    def get_base_queryset(self):
        return RECORD_DATASETS[self.dataset]['queryset'](self.request.user)

    def get_queryset(self):
        queryset = super().get_queryset()
        date_field = RECORD_DATASETS[self.dataset]['date_field']
        for param, lookup in (('from', 'gte'), ('to', 'lte')):
            value = parse_date(self.request.GET.get(param, '').strip())
            if value:
                queryset = queryset.filter(**{f'{date_field}__{lookup}': value})
        return queryset

    def get_column_options(self, column):
        if column.key == 'program':
            return [{'value': str(row.pk), 'label': row.name}
                    for row in TrainingProgram.objects.order_by('name')]
        if column.key == 'org_unit':
            return [{'value': row.code, 'label': row.name}
                    for row in OrgUnit.objects.filter(is_active=True).order_by('name')]
        return column.options

    def get_row_url(self, obj):
        if self.dataset == 'events':
            return reverse('training:event_detail', args=[obj.pk])
        if self.dataset == 'needs':
            return reverse('training:need_detail', args=[obj.pk])
        if self.dataset == 'plans':
            return reverse('training:plan_detail', args=[obj.pk])
        return ''

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        spec = RECORD_DATASETS[self.dataset]
        context.update(
            page_title='سجل المؤشرات',
            page_subtitle='استعراض السجلات التفصيلية خلف مؤشرات لوحة التدريب',
            page_icon='chart',
            dataset=self.dataset,
            dataset_tabs=[
                {'key': key, 'label': value['title']} for key, value in RECORD_DATASETS.items()
            ],
            date_field_label=spec['date_field'],
            table_extra_params={
                'dataset': self.dataset,
                'from': self.request.GET.get('from', ''),
                'to': self.request.GET.get('to', ''),
            },
        )
        return context


EVENT_FORM_FIELDS = [
    'source', 'plan_item', 'program', 'name', 'exceptional_reason',
    'delivery_type', 'delivery_mode', 'online_link', 'start_date', 'end_date',
    'target_count', 'owner_file_number', 'owner_name', 'notes',
]


def event_change_error(event, start_date, end_date, target_count, item=None, *, check_plan=True):
    if target_count <= 0:
        return 'العدد المستهدف مطلوب.'
    if end_date < start_date:
        return 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.'
    groups = event.groups.exclude(status=Statuses.CANCELLED)
    capacity = groups.aggregate(total=Sum('capacity'))['total'] or 0
    if target_count < capacity:
        return f'العدد المستهدف الجديد أقل من إجمالي سعة المجموعات القائمة ({capacity}).'
    if (groups.filter(start_date__lt=start_date).exists()
            or groups.filter(end_date__gt=end_date).exists()):
        return 'الفترة الجديدة لا تشمل جميع مواعيد مجموعات الحدث.'
    if check_plan and event.plan_item_id:
        item = item or event.plan_item
        return item.validate_event_allocation(
            target_count, start_date, end_date, event.delivery_type,
            event.program, existing=event)
    return None


def event_form_class():
    def extra_clean(form, data):
        source = data.get('source')
        item = data.get('plan_item')
        mode = data.get('delivery_mode')
        if source == NameOf.FROM_PLAN and item:
            # البرنامج والاسم يورَّثان من بند الخطة، ولا معنى لمبرر استثنائي معه.
            data['program'] = item.program
            data['name'] = (data.get('name') or '').strip() or item.title
            data['exceptional_reason'] = ''
        elif source == NameOf.EXCEPTIONAL:
            data['plan_item'] = None
            data['exceptional_reason'] = (data.get('exceptional_reason') or '').strip()
        # الرابط له معنى فقط عند التنفيذ أونلاين؛ نمسح أي قيمة قديمة في غيره.
        if mode != NameOf.ONLINE:
            data['online_link'] = ''
        program = data.get('program')
        delivery = data.get('delivery_type')
        if program and delivery and program.allowed_delivery_type not in {delivery, NameOf.BOTH}:
            form.add_error('delivery_type', 'نوع التنفيذ غير مسموح به في البرنامج المختار.')
        if source == NameOf.EXCEPTIONAL and not (data.get('exceptional_reason') or '').strip():
            form.add_error('exceptional_reason', 'مبرر التنفيذ الاستثنائي مطلوب.')
        if source == NameOf.FROM_PLAN and not item:
            form.add_error('plan_item', 'اختر بند الخطة المرتبط بالحدث.')
        start = data.get('start_date')
        end = data.get('end_date')
        if start and end and end < start:
            form.add_error('end_date', 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.')
        if program and program.status != Statuses.APPROVED:
            form.add_error('program', 'لا يمكن إنشاء حدث إلا لبرنامج معتمد.')
        target = data.get('target_count')
        if target is not None and target <= 0:
            form.add_error('target_count', 'العدد المستهدف يجب أن يكون أكبر من صفر.')
        if mode == NameOf.ONLINE and not (data.get('online_link') or '').strip():
            form.add_error('online_link', 'رابط التدريب مطلوب عند اختيار التنفيذ أونلاين.')
        if (source == NameOf.FROM_PLAN and item and program and delivery
                and target and start and end):
            existing = form.instance if form.instance.pk else None
            error = item.validate_event_allocation(
                target, start, end, delivery, program, existing=existing)
            if error:
                form.add_error(None, error)

    base = build_model_form(TrainingEvent, EVENT_FORM_FIELDS, extra_clean=extra_clean)

    class EventForm(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            source = (self.data.get('source') if self.is_bound
                      else self.initial.get('source', NameOf.FROM_PLAN))
            derives_from_plan = source == NameOf.FROM_PLAN
            self.fields['program'].required = not derives_from_plan
            self.fields['name'].required = not derives_from_plan
            self.fields['plan_item'].label = 'بند الخطة'
            self.fields['target_count'].widget.attrs['min'] = 1

    return EventForm


class TrainingEventListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'الأحداث-التدريبية'
    table_export_title = 'الأحداث التدريبية'
    table_audit_entity = 'TrainingEvent'
    table_default_size = 25
    table_max_export = 5000
    table_search_fields: ClassVar[list[str]] = ['code', 'name', 'program__name', 'owner_name']
    table_columns: ClassVar[list[Column]] = [
        Column('code', 'رقم الحدث', sort_field='code', align='end'),
        Column('name', 'الحدث', sort_field='name', sub=lambda o: o.program.name),
        Column('delivery_type', 'نوع التدريب', filter='select', sort_field='delivery_type',
               export=lambda o: o.get_delivery_type_display()),
        Column('start_date', 'البداية', filter='none', align='end', sort_field='start_date'),
        Column('end_date', 'النهاية', filter='none', align='end', sort_field='end_date'),
        Column('groups', 'المجموعات', filter='none', align='end', export=lambda o: getattr(o, 'group_count', 0)),
        Column('capacity', 'السعة', filter='none', align='end', export=lambda o: o.total_capacity),
        Column('nominations_count', 'المرشحون', filter='none', align='end',
               export=lambda o: getattr(o, 'confirmed_total', 0)),
        Column('owner_name', 'مسئول الحدث', sort_field='owner_name'),
        Column('status', 'الحالة', filter='select', sort_field='status', tone=lambda o: o.status_tone,
               export=lambda o: o.status_label),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        queryset = scoped_events(self.request.user).select_related(
            'program', 'plan_item').prefetch_related('groups').annotate(
            group_count=Count('groups', distinct=True),
            confirmed_total=Count('nominations', filter=Q(nominations__status='Confirmed'), distinct=True),
        )
        return queryset.order_by('-start_date')

    def get_row_url(self, obj):
        return reverse('training:event_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        actions = [{'label': 'فتح', 'icon': 'eye', 'url': reverse('training:event_detail', args=[obj.pk])}]
        if self.request.user.has_cap(Caps.TRAINING_EVENTS):
            # التعديل المباشر متاح للمسودة والمعادة فقط، ويفتح كنافذة منبثقة.
            actions.append({
                'label': 'تعديل', 'icon': 'edit',
                'url': reverse('training:event_edit', args=[obj.pk]),
                'modal': obj.status in EVENT_HEADER_EDITABLE,
            })
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='الأحداث التدريبية',
            page_subtitle='كل الأحداث وفق نطاق صلاحيتك، مع البحث والتصفية والتصدير',
            page_icon='calendar', create_url=reverse('training:event_create'),
            can_create=self.request.user.has_cap(Caps.TRAINING_EVENTS),
        )
        return context


class EventPlanFormMixin:
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['plan_item'].queryset = TrainingPlanItem.objects.filter(
            plan__in=scoped_plans(self.request.user),
            plan__status__in={Statuses.APPROVED, Statuses.IN_PROGRESS},
        ).select_related('plan', 'program', 'initiative_settings').prefetch_related('need_links')
        usage = TrainingEvent.objects.exclude(status=Statuses.CANCELLED)
        if form.instance.pk:
            usage = usage.exclude(pk=form.instance.pk)
        totals = dict(usage.filter(plan_item__in=form.fields['plan_item'].queryset)
                      .values('plan_item_id').annotate(total=Sum('target_count'))
                      .values_list('plan_item_id', 'total'))
        choices = {}
        for item in form.fields['plan_item'].queryset:
            choices[str(item.pk)] = {
                'program': str(item.program_id), 'name': item.title,
                'remaining': max(0, item.target_count - totals.get(item.pk, 0)),
                'start': max(filter(None, [item.period_from, item.plan.start_date])).isoformat(),
                'end': min(filter(None, [item.period_to, item.plan.end_date])).isoformat(),
                'delivery': item.delivery_type if (item.source_type == 'CentralInitiative'
                    or (item.program_id and item.program.allowed_delivery_type != NameOf.BOTH)) else '',
            }
        selected = self.request.GET.get('plan_item')
        if not form.is_bound and not form.instance.pk and selected in choices:
            choice = choices[selected]
            form.initial.update(source=NameOf.FROM_PLAN, plan_item=selected, program=choice['program'],
                                name=choice['name'], target_count=choice['remaining'],
                                start_date=choice['start'], end_date=choice['end'],
                                delivery_type=choice['delivery'] or NameOf.INTERNAL)
        form.fields['source'].widget.attrs['data-event-plans'] = json.dumps(choices, ensure_ascii=False)
        form.fields['program'].queryset = TrainingProgram.objects.filter(status=Statuses.APPROVED)
        return form


class TrainingEventCreateView(EventPlanFormMixin, ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_EVENTS
    model = TrainingEvent
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return event_form_class()

    def form_valid(self, form):
        with transaction.atomic():
            item_id = form.cleaned_data['plan_item'].pk if form.cleaned_data.get('plan_item') else None
            item = None
            if form.cleaned_data['source'] != 'Exceptional':
                item = (TrainingPlanItem.objects.select_for_update()
                        .select_related('plan', 'program').filter(pk=item_id).first())
                if item is None:
                    form.add_error(None, 'بند الخطة غير موجود.')
                    return self.form_invalid(form)
                # إعادة التحقق داخل الـ transaction بعد select_for_update لمنع race condition.
                # event_form_class extra_clean يتحقق بدون lock أثناء form.is_valid().
                data = form.cleaned_data
                error = item.validate_event_allocation(
                    data['target_count'], data['start_date'], data['end_date'],
                    data['delivery_type'], data['program'])
                if error:
                    form.add_error(None, error)
                    return self.form_invalid(form)
            form.instance.created_by = self.request.user
            if form.cleaned_data['source'] == 'Exceptional':
                form.instance.plan_item = None
            response = super().form_valid(form)
            _record_event_state(self.object, self.request.user.username,
                                reason='إنشاء الحدث')
            if item:
                TrainingPlanItem.refresh_many([item], persist=True)
                _sync_plan_item_needs(item.pk)
            audit(actor=self.request.user, action='Create', module='training', entity='TrainingEvent',
                  entity_id=self.object.pk, details=self.object.name, request=self.request)
            messages.success(self.request, f'تم إنشاء الحدث {self.object.code}. أكمل التفاصيل من شاشة إدارة الحدث.')
            return response

    def get_success_url(self):
        return reverse('training:event_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='حدث تدريبي جديد',
                       page_subtitle='بيانات مختصرة ثم تُستكمل التفاصيل من شاشة الحدث',
                       page_icon='calendar', back_url=reverse('training:events'))
        return context


EVENT_HEADER_EDITABLE = {Statuses.DRAFT, Statuses.RETURNED}


class TrainingEventUpdateView(EventPlanFormMixin, ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    """تعديل بيانات الحدث متاح للمسودة والمعادة فقط؛ بعد الاعتماد يُستخدم طلب التعديل."""

    capability = Caps.TRAINING_EVENTS
    model = TrainingEvent
    template_name = 'training/model_form.html'
    context_object_name = 'object'

    def _check_editable(self):
        # الـ pk متاح من kwargs مباشرة — get_object() يُستدعى مرة واحدة هنا فقط
        event = self.get_object()
        if event.status not in EVENT_HEADER_EDITABLE:
            messages.error(self.request,
                           'لا يمكن تعديل بيانات الحدث بعد اعتماده؛ استخدم «طلب تعديل» من تبويب السجل.')
            return False
        return True

    def get(self, request, *args, **kwargs):
        if not self._check_editable():
            return redirect('training:event_detail', pk=kwargs['pk'])
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not self._check_editable():
            return redirect('training:event_detail', pk=kwargs['pk'])
        return super().post(request, *args, **kwargs)

    def get_form_class(self):
        return event_form_class()

    def get_queryset(self):
        allowed = scoped_events(self.request.user).values('pk')
        return TrainingEvent.objects.filter(pk__in=allowed).select_related('program')

    def form_valid(self, form):
        with transaction.atomic():
            existing = (TrainingEvent.objects.select_for_update()
                        .filter(pk=self.object.pk).first())
            if existing is None or existing.status not in EVENT_HEADER_EDITABLE:
                form.add_error(None, 'لا يمكن تعديل بيانات الحدث في حالته الحالية.')
                return self.form_invalid(form)
            data = form.cleaned_data
            old_item_id = existing.plan_item_id
            item_id = data['plan_item'].pk if data.get('plan_item') else None
            item = None
            if data['source'] != 'Exceptional':
                item = (TrainingPlanItem.objects.select_for_update()
                        .select_related('plan', 'program').filter(pk=item_id).first())
                error = item.validate_event_allocation(
                    data['target_count'], data['start_date'], data['end_date'],
                    data['delivery_type'], data['program'], existing=existing,
                ) if item else 'بند الخطة غير موجود.'
                if error:
                    form.add_error(None, error)
                    return self.form_invalid(form)

            groups = existing.groups.exclude(status=Statuses.CANCELLED)
            has_groups = groups.exists()
            error = event_change_error(
                existing, data['start_date'], data['end_date'], data['target_count'],
                check_plan=False)
            if error:
                form.add_error(None, error)
                return self.form_invalid(form)
            if has_groups and (existing.source != data['source'] or old_item_id != item_id):
                form.add_error(None, 'لا يمكن تغيير مصدر الحدث أو بند الخطة مع وجود مجموعات مرتبطة بحصص الوحدات.')
                return self.form_invalid(form)
            if has_groups and (existing.program_id != data['program'].pk
                               or existing.delivery_type != data['delivery_type']
                               or existing.delivery_mode != data['delivery_mode']):
                form.add_error(None, 'لا يمكن تغيير البرنامج أو نوع أو نمط التدريب بعد إضافة مجموعات للحدث.')
                return self.form_invalid(form)

            old_status = existing.status
            if data['source'] == 'Exceptional':
                form.instance.plan_item = None
            elif item:
                form.instance.plan_item = item
            response = super().form_valid(form)
            if old_status != self.object.status:
                _record_event_state(self.object, self.request.user.username,
                                    from_status=old_status, reason='تعديل الحدث')
            item_ids = {item.pk} if item else set()
            if old_item_id:
                item_ids.add(old_item_id)
            if item_ids:
                affected = TrainingPlanItem.objects.select_related('plan').filter(pk__in=item_ids)
                TrainingPlanItem.refresh_many(affected, persist=True)
                for item_id in item_ids:
                    _sync_plan_item_needs(item_id)
            audit(actor=self.request.user, action='Update', module='training', entity='TrainingEvent',
                  entity_id=self.object.pk, details=self.object.name, request=self.request)
            messages.success(self.request, 'تم تحديث الحدث.')
            return response

    def get_success_url(self):
        return reverse('training:event_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault('event', self.object)
        context.update(page_title='تعديل الحدث', page_subtitle=str(self.object), page_icon='calendar',
                       back_url=reverse('training:event_detail', args=[self.object.pk]))
        return context


def readiness(event):
    items = []

    def add(label, ok, note='', warning=False):
        items.append({'label': label, 'state': 'ok' if ok else ('warn' if warning else 'bad'), 'note': note})

    add('برنامج تدريبي معتمد', event.program.status == Statuses.APPROVED, event.program.get_status_display())
    # استعلام واحد للمجموعات مع عدّادات موجودة بدل استعلامات منفصلة لكل مجموعة
    groups = list(
        event.groups.exclude(status=Statuses.CANCELLED)
        .select_related('center', 'hall', 'external_entity')
        .prefetch_related('unit_allocations')
        .annotate(
            has_primary_coordinator=Exists(
                GroupCoordinator.objects.filter(group=OuterRef('pk'), role='Primary')),
            has_trainers=Exists(GroupTrainer.objects.filter(group=OuterRef('pk'))),
            has_days=Exists(EventDay.objects.filter(group=OuterRef('pk'))),
        )
    )
    add('مجموعات التنفيذ', bool(groups), f'{len(groups)} مجموعة')
    for group in groups:
        add(f'موقع المجموعة {group.name}', bool((group.center and (group.hall or group.delivery_mode == NameOf.ONLINE)) or group.external_entity),
            'حدد المركز والقاعة أو الجهة الخارجية')
        add(f'سعة المجموعة {group.name}', group.capacity > 0, f'{group.capacity} مقعد')
        allocated = sum(row.allocated_count for row in group.unit_allocations.all())
        add(f'توزيع وحدات {group.name}', allocated == group.capacity,
            f'{allocated} موزع من {group.capacity}؛ استكمل حصص الوحدات من تعديل المجموعة')
        add(f'منسق المجموعة {group.name}', group.has_primary_coordinator,
            'يلزم منسق رئيسي', warning=True)
        add(f'مدربو المجموعة {group.name}', group.has_trainers, 'لم يُسند مدرب بعد', warning=True)
        add(f'أيام المجموعة {group.name}', group.has_days, 'لم تُضف أيام تدريبية؛ بدونها لا يمكن تسجيل حضور أو نتائج')
    has_target_units = getattr(event, 'has_target_units', None)
    if has_target_units is None:
        has_target_units = event.target_units.exists()
    has_costs = getattr(event, 'has_costs', None)
    if has_costs is None:
        has_costs = event.costs.exists()
    add('الوحدات المستهدفة', has_target_units, 'حدد وحدات وحصص الترشيح')
    add('التقدير المالي', has_costs, 'لم تُسجل تكاليف تقديرية', warning=True)
    return items


def _group_contract_options(event):
    """أوامر الإسناد السارية التي تغطي برنامج الحدث، مع الحصص المتبقية لكل منها."""
    links = (ContractProgram.objects
             .filter(program=event.program, contract__status=Statuses.ACTIVE)
             .select_related('contract__external_entity')
             .order_by('contract__external_entity__name', 'contract__contract_no'))
    usage = _usage_map()
    entities = {}
    rows = []
    for link in links:
        contract = link.contract
        used_capacity, used_groups = usage.get((contract.pk, event.program_id), (0, 0))
        entities[contract.external_entity_id] = contract.external_entity.name
        rows.append({
            'id': contract.pk,
            'entity_id': contract.external_entity_id,
            'label': f'{contract.contract_no} — {contract.external_entity.name}',
            'contracted': link.contracted_count,
            'groups_count': link.groups_count,
            'used_capacity': used_capacity,
            'used_groups': used_groups,
            'remaining_capacity': max(0, link.contracted_count - used_capacity),
            'remaining_groups': max(0, link.groups_count - used_groups),
            'start_date': contract.start_date.strftime('%Y-%m-%d') if contract.start_date else '',
            'end_date': contract.end_date.strftime('%Y-%m-%d') if contract.end_date else '',
        })
    entity_rows = [{'id': pk, 'name': name}
                   for pk, name in sorted(entities.items(), key=lambda item: item[1])]
    return rows, entity_rows


def uses_plan_approval(event):
    return bool(event.source == NameOf.FROM_PLAN and event.plan_item_id
                and event.plan_item.plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS})


def can_transition(event, action, user):
    transitions = {
        'submit': (None, Caps.TRAINING_EVENTS),
        'approve': ({Statuses.PENDING_APPROVAL}, Caps.TRAINING_APPROVE),
        'return': ({Statuses.PENDING_APPROVAL}, Caps.TRAINING_APPROVE),
        'open-nominations': ({Statuses.APPROVED}, Caps.TRAINING_NOMINATIONS),
        'close-nominations': ({Statuses.OPEN_NOMINATION}, Caps.TRAINING_NOMINATIONS),
        'start': ({Statuses.CLOSED_NOMINATION}, Caps.TRAINING_OPERATIONS),
        'submit-results': ({Statuses.IN_PROGRESS}, Caps.TRAINING_ASSESSMENT),
        'approve-results': ({Statuses.IN_PROGRESS, Statuses.PENDING_RESULTS}, Caps.TRAINING_APPROVE),
        'return-results': ({Statuses.PENDING_RESULTS}, Caps.TRAINING_APPROVE),
        'close': ({Statuses.COMPLETED}, Caps.TRAINING_APPROVE),
        'reopen': ({Statuses.CLOSED}, Caps.TRAINING_APPROVE),
        'cancel': (None, Caps.TRAINING_EVENTS),
    }
    required_status, capability = transitions.get(action, (None, None))
    if not capability or not user.has_cap(capability):
        return False
    if action == 'submit' and event.status not in {Statuses.DRAFT, Statuses.RETURNED}:
        return False
    if required_status and event.status not in required_status:
        return False
    return not (action == 'cancel' and event.status in {Statuses.COMPLETED, Statuses.CLOSED, Statuses.CANCELLED})


class TrainingEventDetailView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/event_workspace.html'

    def get_event(self):
        event = get_object_or_404(
            TrainingEvent.objects.select_related('program', 'plan_item__plan')
            .annotate(
                has_target_units=Exists(EventTargetUnit.objects.filter(event=OuterRef('pk'))),
                has_costs=Exists(EventCost.objects.filter(event=OuterRef('pk'))),
            ),
            pk=self.kwargs['pk'],
        )
        if not event_in_scope(self.request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        return event

    def _active_tab(self):
        raw = self.request.GET.get('tab', '')
        tab = LEGACY_TAB_NAMES.get(raw, raw)
        return tab if tab in EVENT_TABS else 'overview'

    def get_context_data(self, **kwargs):
        event = self.get_event()
        user = self.request.user
        tab = self._active_tab()
        # فحص الجاهزية جزء من ملخص الحدث فقط — لا ننفّذ استعلاماته في بقية التبويبات
        setup = event.status in {Statuses.DRAFT, Statuses.RETURNED, Statuses.PENDING_APPROVAL,
                                 Statuses.APPROVED, Statuses.OPEN_NOMINATION, Statuses.CLOSED_NOMINATION}
        checks = readiness(event) if tab == 'overview' and setup else []
        can_submit_results = can_transition(event, 'submit-results', user)
        can_approve_results = can_transition(event, 'approve-results', user)
        results_blocker = (
            event_results_error(event)
            if (can_submit_results or can_approve_results)
            else ''
        )
        missing_results = event_missing_results(event) if results_blocker else []
        actions = {action.replace('-', '_'): can_transition(event, action, user) for action in
                   ['submit', 'approve', 'return', 'open-nominations', 'close-nominations', 'start',
                    'submit-results', 'approve-results', 'return-results', 'close', 'reopen',
                    'cancel']}
        results_blocked_action = ''
        if can_approve_results:
            actions['submit_results'] = False
        if results_blocker:
            actions['submit_results'] = False
            actions['approve_results'] = False
            results_blocked_action = 'approve_results' if can_approve_results else 'submit_results'
        undo = event_undo_rule(event)
        if not (undo and user.has_cap(undo['capability'])):
            undo = None
        actions['undo'] = bool(undo)
        context = super().get_context_data(**kwargs)
        context.update(
            event=event, tab=tab,
            primary_tab='groups' if tab in {'groups', 'schedule', 'team', 'resources'} else tab,
            setup_sections=[('groups', 'المجموعات والحصص'), ('schedule', 'الجدول والجلسات'),
                            ('team', 'المدربون والمنسقون'), ('resources', 'التجهيزات والمواد')],
            tabs=EVENT_WORKSPACE_TABS,
            # مؤشر مراحل دورة عمل الحدث — كل مرحلة تقود إلى التبويب العملي المرتبط بها
            stages_map=[
                {'key': Statuses.DRAFT,            'label': 'مسودة',        'tab': 'groups'},
                {'key': Statuses.PENDING_APPROVAL, 'label': 'قيد الاعتماد', 'tab': 'history'},
                {'key': Statuses.APPROVED,         'label': 'معتمد',        'tab': 'groups'},
                {'key': Statuses.OPEN_NOMINATION,  'label': 'ترشيحات',      'tab': 'nominations'},
                {'key': Statuses.IN_PROGRESS,      'label': 'تنفيذ',        'tab': 'operations'},
                {'key': Statuses.PENDING_RESULTS,  'label': 'نتائج',        'tab': 'results'},
                {'key': Statuses.COMPLETED,        'label': 'مكتمل',        'tab': 'results'},
            ],
            # حالة «إغلاق الترشيحات» تُبرز مرحلة الترشيحات، والحدث المغلق يُبرز مرحلة الاكتمال
            active_stage={
                Statuses.CLOSED_NOMINATION: Statuses.OPEN_NOMINATION,
                Statuses.CLOSED: Statuses.COMPLETED,
                Statuses.RETURNED: Statuses.DRAFT,
            }.get(event.status, event.status),
            stages_done={
                Statuses.PENDING_APPROVAL: {Statuses.DRAFT},
                Statuses.APPROVED:         {Statuses.DRAFT, Statuses.PENDING_APPROVAL},
                Statuses.OPEN_NOMINATION:  {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED},
                Statuses.CLOSED_NOMINATION:{Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                                            Statuses.OPEN_NOMINATION},
                Statuses.IN_PROGRESS:      {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                                            Statuses.OPEN_NOMINATION},
                Statuses.PENDING_RESULTS:  {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                                            Statuses.OPEN_NOMINATION, Statuses.IN_PROGRESS},
                Statuses.COMPLETED:        {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                                            Statuses.OPEN_NOMINATION, Statuses.IN_PROGRESS,
                                            Statuses.PENDING_RESULTS},
                Statuses.CLOSED:           {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                                            Statuses.OPEN_NOMINATION, Statuses.IN_PROGRESS,
                                            Statuses.PENDING_RESULTS, Statuses.COMPLETED},
            }.get(event.status, set()),
            show_readiness=setup,
            readiness=checks,
            readiness_pending=[check for check in checks if check['state'] != 'ok'],
            readiness_done=[check for check in checks if check['state'] == 'ok'],
            groups=event.groups.select_related(
                'center', 'hall', 'external_entity', 'contract', 'readiness',
                'completion_report').prefetch_related(
                'days__sessions__trainer', 'days__sessions__material',
                'trainers__trainer', 'coordinators__coordinator',
                'equipment__equipment_type',
                'materials__material', 'materials__material_version',
                'unit_allocations__target_unit', 'nominations').annotate(
                # المؤكد لكل مجموعة في استعلام واحد — بدل عدّ منفصل لكل صف
                confirmed_total=Count('nominations', filter=Q(nominations__status='Confirmed'))).all(),
            # عدّادات شارات التبويبات — استعلامات خفيفة بدل تحميل البيانات كاملة
            confirmed_count=event.nominations.filter(status='Confirmed').count(),
            results_count=active_results(event.results).count(),
            tests_count=(AssessmentTest.objects.filter(group__event=event).count()
                         if tab in {'overview', 'results'} else None),
            evaluation_links_count=event.evaluation_links.count(),
            can_manage=(user.has_cap(Caps.TRAINING_EVENTS) and not event_item_mutation_error(event)),
            can_issue_certificates=(user.has_cap(Caps.TRAINING_EVENTS) and user.has_cap(Caps.TRAINING_APPROVE)),
            can_print_certificates=can_print_certificate(user, event),
            can_print_event_certificates=can_print_event_certificates(user, event),
            can_edit_header=(user.has_cap(Caps.TRAINING_EVENTS)
                             and event.status in EVENT_HEADER_EDITABLE),
            can_request_change=(user.has_cap(Caps.TRAINING_EVENTS)
                                and event.status not in {Statuses.DRAFT, Statuses.CANCELLED}),
            can_approve_change=user.has_cap(Caps.TRAINING_APPROVE),
            item_permissions={key: user.has_any(*spec['capabilities']) and not event_item_mutation_error(event)
                              for key, spec in EVENT_ITEM_TYPES.items()},
            can_approve=user.has_cap(Caps.TRAINING_APPROVE),
            can_nominate=user.has_cap(Caps.TRAINING_NOMINATIONS),
            can_direct_nominate=(user.has_cap(Caps.TRAINING_NOMINATIONS)
                                 and event.status in {Statuses.OPEN_NOMINATION, Statuses.APPROVED}),
            can_operate=user.has_cap(Caps.TRAINING_OPERATIONS) and not event_item_mutation_error(event),
            can_assess=user.has_cap(Caps.TRAINING_ASSESSMENT),
            plan_approval=uses_plan_approval(event),
            actions=actions,
            undo=undo,
            results_blocker=results_blocker,
            missing_results=missing_results[:5],
            missing_results_more=max(0, len(missing_results) - 5),
            results_blocked_action=results_blocked_action,
            page_title=f'{event.code} · {event.name}',
            page_subtitle=f'{event.program.name} · {event.get_delivery_type_display()}',
            page_icon='calendar',
        )
        context['all_groups'] = context['groups'].exclude(status=Statuses.CANCELLED)
        group_id = self.request.GET.get('group', '')
        selected = context['groups'].filter(pk=int(group_id)).first() if group_id.isdigit() else None
        if selected and tab in {'schedule', 'team', 'resources'}:
            context['groups'] = context['groups'].filter(pk=selected.pk)
        context['selected_group'] = selected
        optional_stages = {Statuses.PENDING_RESULTS}
        if context['plan_approval']:
            optional_stages.add(Statuses.PENDING_APPROVAL)
        context['stages_map'] = [stage for stage in context['stages_map']
                                 if stage['key'] not in optional_stages or stage['key'] == event.status]
        context['group_query'] = f'&group={selected.pk}' if selected else ''
        # سياق خاص بكل تبويب — لا تُنفَّذ استعلاماته إلا عند فتح التبويب
        if tab == 'overview':
            context['next_step'] = {
                Statuses.DRAFT: ('مسؤول الحدث', 'استكمال تجهيز المجموعات', 'groups'),
                Statuses.RETURNED: ('مسؤول الحدث', 'معالجة ملاحظات الإرجاع', 'history'),
                Statuses.PENDING_APPROVAL: ('مسؤول الاعتماد', 'مراجعة الحدث', 'history'),
                Statuses.APPROVED: ('مسؤول الترشيحات', 'فتح الترشيحات', 'nominations'),
                Statuses.OPEN_NOMINATION: ('مسؤول الترشيحات', 'متابعة حصص الوحدات', 'nominations'),
                Statuses.CLOSED_NOMINATION: ('مسؤول التنفيذ', 'مراجعة الجاهزية وبدء التنفيذ', 'operations'),
                Statuses.IN_PROGRESS: ('المنسق', 'استكمال التنفيذ ومراجعة النتائج', 'operations'),
                Statuses.PENDING_RESULTS: ('مسؤول الاعتماد', 'مراجعة النتائج', 'results&section=results'),
                Statuses.COMPLETED: ('إدارة الحدث', 'مراجعة الشهادات والإغلاق', 'results&section=certificates'),
            }.get(event.status)
        if tab == 'groups':
            context.update(
                group_form=scoped_item_form(event, EVENT_ITEM_TYPES['group']),
            )
        elif tab == 'schedule':
            context.update(
                trainers=Trainer.objects.filter(status=Statuses.ACCREDITED),
                materials=ScientificMaterial.objects.filter(is_active=True),
            )
        elif tab == 'team':
            context.update(
                trainer_form=scoped_item_form(event, EVENT_ITEM_TYPES['trainer']),
                trainers=Trainer.objects.filter(status=Statuses.ACCREDITED),
                coordinators=Coordinator.objects.filter(is_active=True),
            )
        elif tab == 'resources':
            program_materials = ScientificMaterial.objects.filter(is_active=True, programs=event.program)
            context.update(
                equipment_types=EquipmentType.objects.filter(is_active=True),
                supply_centers=TrainingCenter.objects.filter(status=Statuses.ACTIVE),
                program_materials=program_materials,
                other_materials=ScientificMaterial.objects.filter(is_active=True).exclude(
                    pk__in=program_materials.values('pk')),
                material_versions=MaterialVersion.objects.filter(
                    status=Statuses.APPROVED).select_related('material'),
            )
        elif tab == 'costs':
            context.update(costs=event.costs.select_related('group', 'contract').all())
        elif tab == 'nominations':
            unit_names = {unit.org_unit_code: unit.org_unit_name
                          for unit in event.target_units.all()}
            delegations = list(event.delegations.order_by('-created_at'))
            for row in delegations:
                row.from_org_unit_name = unit_names.get(row.from_org_unit_code, '')
            context.update(
                requests=event.nomination_requests.select_related('target_unit')
                .order_by('org_unit_code'),
                delegations=delegations,
                nominations=event.nominations.select_related('group', 'target_unit').all()[:200],
                nominations_total=event.nominations.count(),
                apologies=[{'row': item, 'reason_label': APOLOGY_REASON_LABELS.get(item.reason, item.reason)}
                           for item in event.apologies.select_related(
                               'nomination', 'nomination__group').order_by('-created_at')[:200]],
                apologies_total=event.apologies.count(),
                target_units=event.target_units.prefetch_related('jobs', 'groups').all(),
                can_review_apologies=user.has_cap(Caps.TRAINING_APPROVE),
                can_add_apology=(user.has_cap(Caps.TRAINING_NOMINATIONS)
                                 or user.has_cap(Caps.TRAINING_APPROVE)),
                apology_candidates=[
                    {'row': item, 'label': f'{item.employee_name} — {item.group.name}'}
                    for item in event.nominations.select_related('group')
                    .exclude(status__in=CLOSED_NOMINATION_STATUSES)
                    .order_by('employee_name')[:300]],
                apology_reasons=APOLOGY_REASONS,
                pending_apologies=event.apologies.filter(
                    status=Statuses.PENDING_APPROVAL).count(),
            )
            if context['can_nominate']:
                codes = set()
                for unit in event.target_units.all():
                    codes.add(unit.org_unit_code)
                    if unit.include_sub_units:
                        org = OrgUnit.objects.filter(code=unit.org_unit_code).first()
                        if org:
                            codes.update(org.descendants.values_list('code', flat=True))
                nominated = set(event.nominations.values_list('employee_file_number', flat=True))
                employees = Employee.objects.filter(service_status='Active')
                if codes:
                    employees = employees.filter(org_unit_code__in=codes)
                context['eligible_employees'] = employees.exclude(
                    file_number__in=nominated).order_by('full_name')[:500]
        elif tab == 'operations':
            if self.request.GET.get('section', 'today') == 'today':
                gaps = []
                pending = dict(active_results(event.results).exclude(status='PendingReview')
                               .values('group_id').annotate(n=Count('pk')).values_list('group_id', 'n').order_by())
                recorded = dict(AttendanceRecord.objects.filter(
                    sheet__group__event=event, sheet__day__date=timezone.localdate(),
                    nomination__status='Confirmed').values('sheet__group_id')
                    .annotate(n=Count('employee_file_number', distinct=True))
                    .values_list('sheet__group_id', 'n').order_by())
                for group in context['groups']:
                    if group.status == Statuses.CANCELLED:
                        continue
                    today = next((day for day in group.days.all() if day.date == timezone.localdate()), None)
                    missing = max(0, group.confirmed_total - recorded.get(group.pk, 0)) if today else 0
                    incomplete = max(0, group.confirmed_total - pending.get(group.pk, 0))
                    if missing or incomplete:
                        gaps.append((group, today, missing, incomplete))
                context['operation_gaps'] = gaps
            context.update(
                group_issues=GroupIssue.objects.filter(group__event=event)
                .select_related('group')[:200],
                open_issues=GroupIssue.objects.filter(
                    group__event=event, status='Open').count(),
                today_sessions=list(EventSession.objects.filter(
                    day__group__event=event, day__date=timezone.localdate(),
                    counts_as_training=True,
                ).select_related('day__group', 'trainer')
                .order_by('day__group__name', 'start_time')[:200]),
                issue_categories=GroupIssue._meta.get_field('category').choices,
            )
        elif tab == 'results':
            tests = list(AssessmentTest.objects.filter(group__event=event)
                         .select_related('group').order_by('group', 'test_date', 'name'))
            # «الدرجات» تتطلب إما صلاحية تقييم/نتائج أو تكليف منسق بالمجموعة —
            # نحسبها لكل اختبار مرة واحدة بدل استعلام لكل صف.
            enters_all = (user.is_global or user.is_superuser
                          or user.has_cap(Caps.TRAINING_SUPERVISE)
                          or user.has_cap(Caps.TRAINING_ASSESSMENT))
            if enters_all:
                assigned = {test.group_id for test in tests}
            elif user.employee_file_number:
                assigned = set(GroupCoordinator.objects.filter(
                    Q(coordinator_file_number=user.employee_file_number)
                    | Q(coordinator__file_number=user.employee_file_number),
                    group_id__in={test.group_id for test in tests},
                ).values_list('group_id', flat=True))
            else:
                assigned = set()
            for test in tests:
                test.can_enter = test.group_id in assigned
            active_event_results = active_results(event.results)
            event_certificates = Certificate.objects.filter(
                group__event=event).exclude(group__status=Statuses.CANCELLED)
            if self.request.GET.get('section') == 'certificates' and context['can_issue_certificates']:
                pending = set()
                for row in active_event_results.filter(approved=True, certificate__isnull=True):
                    if result_certificate_type(row, event.program):
                        pending.add(row.group_id)
                for group in context['groups']:
                    group.can_issue = group.pk in pending
            context.update(
                results=employee_page(self.request, active_event_results.select_related('group').order_by('employee_name', 'pk')),
                results_count=active_event_results.count(),
                tests=tests,
                tests_count=len(tests),
                certificates=employee_page(self.request, event_certificates.select_related('group', 'result').order_by('-issued_at', '-pk')),
                event_cert_count=event_certificates.filter(revoked=False).count(),
            )
        elif tab == 'evaluations':
            links = list(event.evaluation_links
                         .select_related('template', 'template_version')
                         .order_by('template__name'))
            # عدّادات الاستمارات الورقية لكل رابط — لكشف «مطبوعة ولم تُدخل»
            form_counts = {
                row['link_id']: row for row in EvaluationPaperForm.objects
                .filter(link__in=links)
                .values('link_id')
                .annotate(printed=Count('id', filter=Q(status='Printed')),
                          used=Count('id', filter=Q(status='Used')))
            }
            for link in links:
                counts = form_counts.get(link.pk, {})
                link.paper_printed = counts.get('printed', 0)
                link.paper_used = counts.get('used', 0)
                link.paper_pending = link.paper_printed - link.paper_used
            type_labels = dict(EVALUATION_TYPES)
            summary = list(EvaluationResponse.objects.filter(event=event)
                .values('template', 'template__name', 'template__type')
                .annotate(responses=Count('id', distinct=True), average=Avg('answers__number_value'))
                .order_by('-responses'))
            for item in summary:
                item['type_label'] = type_labels.get(item['template__type'], item['template__type'])
            context.update(
                evaluation_links=links,
                evaluation_summary=summary,
                evaluation_summary_count=len(summary),
                evaluation_templates=EvaluationTemplate.objects.filter(
                    status=Statuses.APPROVED, archived=False).order_by('name'),
                can_link_evaluations=user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_MASTERS),
                can_print_evaluations=user.has_any(Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT),
            )
        elif tab == 'history':
            context.update(
                history=event.history.all()[:50],
                change_requests=event.change_requests.order_by('-created_at').all(),
            )
        results_tab_sections = [
            ('tests', 'الاختبارات والدرجات', context.get('tests_count')),
            ('results', 'نتائج المتدربين', context.get('results_count')),
        ]
        if tab == 'results':
            # الشهادات الصادرة والطباعة متاحة لكل من يطّلع على النتائج؛
            # قسم «إصدار شهادات المجموعات» داخلها مقصور على can_approve.
            results_tab_sections.append(
                ('certificates', 'الشهادات', context['certificates'].paginator.count) )
        sections = {
            'nominations': [
                ('requests', 'طلبات الوحدات',
                 sum(1 for row in context.get('requests', ()) if row.status == Statuses.OPEN)),
                ('people', 'المرشحون', context.get('nominations_total', 0)),
                ('apologies', 'الاعتذارات', context.get('pending_apologies', 0)),
                ('delegations', 'تفويض الترشيح',
                 sum(1 for row in context.get('delegations', ()) if row.status == 'Active')),
            ],
            'operations': [
                ('today', 'تنفيذ اليوم', context.get('today_sessions') and len(context['today_sessions'])),
                ('readiness', 'الجاهزية', None),
                ('attendance', 'الحضور', None),
                ('issues', 'المشكلات', context.get('open_issues', 0)),
                ('completion', 'الإتمام', None),
            ],
            'results': results_tab_sections,
            'evaluations': [
                ('links', 'الاستبيانات', context.get('evaluation_links_count')),
                ('summary', 'ملخص الردود', context.get('evaluation_summary_count')),
            ],
        }.get(tab, [])
        if sections:
            section = self.request.GET.get('section', sections[0][0])
            context.update(workspace_sections=sections,
                           workspace_section=section if section in {s[0] for s in sections}
                           else sections[0][0])
        return context

    def get(self, request, *args, **kwargs):
        export = (request.GET.get('export') or '').lower()
        if export in {'csv', 'xlsx', 'pdf'}:
            return self._export_workspace(request, export)
        return super().get(request, *args, **kwargs)

    def _export_groups(self, event):
        """مجموعات الحدث بكل ما تحتاجه أقسام التصدير في استعلامات مُسبقّة."""
        return (event.groups
                .select_related('center', 'hall', 'external_entity', 'contract',
                                'readiness', 'completion_report')
                .prefetch_related('days__sessions__trainer', 'trainers__trainer',
                                  'coordinators__coordinator', 'equipment__equipment_type',
                                  'materials__material', 'materials__material_version',
                                  'unit_allocations__target_unit')
                .annotate(confirmed_total=Count('nominations', distinct=True,
                                                filter=Q(nominations__status='Confirmed')),
                          trainers_total=Count('trainers', distinct=True),
                          coordinators_total=Count('coordinators', distinct=True),
                          days_total=Count('days', distinct=True))
                .order_by('start_date', 'name'))

    def _workspace_sections(self, event, tab, only=None, group_id=None):
        """أقسام [{key, heading, headers, rows}] مطابقة لجداول التبويب — بدون أعمدة الإجراءات.
        only/group_id يقيّدان الناتج لجدول واحد (زر التصدير الخاص بكل جدول)."""
        builders = {
            'groups': self._sections_groups,
            'team': self._sections_team,
            'resources': self._sections_resources,
            'costs': self._sections_costs,
            'nominations': self._sections_nominations,
            'operations': self._sections_operations,
            'results': self._sections_results,
            'evaluations': self._sections_evaluations,
            'history': self._sections_history,
        }
        if tab == 'schedule':
            sections = self._sections_schedule(event, group_id)
        else:
            sections = builders.get(tab, self._sections_history)(event)
        if only:
            sections = [section for section in sections if section.get('key') == only]
        return sections

    def _sections_groups(self, event):
        sections = []
        groups = list(self._export_groups(event))
        sections.append({
            'key': 'groups', 'heading': 'مجموعات التنفيذ',
            'headers': ['المجموعة', 'الكود', 'الفترة', 'السعة', 'الموقع',
                        'المدربون', 'المنسقون', 'الحالة'],
            'rows': [[group.name, group.code,
                      f'{_export_date(group.start_date)} — {_export_date(group.end_date)}',
                      group.capacity, _group_place(group),
                      group.trainers_total, group.coordinators_total,
                      group.get_status_display()] for group in groups],
        })
        sections.append({
            'key': 'unit-allocations', 'heading': 'توزيع الوحدات على المجموعات',
            'headers': ['المجموعة', 'الوحدة', 'العدد المخصص'],
            'rows': [[group.name, allocation.target_unit.org_unit_name,
                      allocation.allocated_count]
                     for group in groups for allocation in group.unit_allocations.all()],
        })
        return sections

    def _sections_schedule(self, event, group_id):
        sections = []
        rows = []
        for group in self._export_groups(event):
            if group_id and group.pk != group_id:
                continue
            days = list(group.days.all())
            if not days:
                rows.append([group.name, '—', '—', 'لا توجد أيام مجدولة',
                             '—', '—', '—', '0'])
                continue
            for day in days:
                sessions = list(day.sessions.all())
                if not sessions:
                    rows.append([group.name, _export_date(day.date), day.title or '—',
                                 'لا توجد جلسات', '—', '—', '—', '0'])
                for session in sessions:
                    rows.append([group.name, _export_date(day.date), day.title or '—',
                                 session.title, _export_time(session.start_time),
                                 _export_time(session.end_time),
                                 session.trainer.full_name if session.trainer else '—',
                                 session.hours])
        sections.append({'key': 'schedule', 'heading': 'الجداول الزمنية والجلسات',
                         'headers': ['المجموعة', 'التاريخ', 'عنوان اليوم', 'النشاط',
                                     'من', 'إلى', 'المدرب', 'الساعات'],
                         'rows': rows})
        return sections

    def _sections_team(self, event):
        sections = []
        rows = []
        for group in self._export_groups(event):
            for item in group.trainers.all():
                rows.append([
                    group.name, 'مدرب',
                    item.trainer_name or (item.trainer.full_name if item.trainer else '—'),
                    item.trainer.get_trainer_type_display() if item.trainer
                    else item.get_assignment_type_display(),
                    item.calculated_hours, item.calculated_days,
                    item.get_confirmation_status_display(), item.notes or '—'])
            for item in group.coordinators.all():
                rows.append([
                    group.name, 'منسق',
                    item.name or (item.coordinator.full_name if item.coordinator else '—'),
                    item.get_role_display(), item.calculated_hours, item.calculated_days,
                    '—', item.notes or '—'])
        sections.append({'key': 'team', 'heading': 'فريق المجموعات',
                         'headers': ['المجموعة', 'النوع', 'الاسم', 'التصنيف',
                                     'الساعات', 'الأيام', 'الحالة', 'ملاحظات'],
                         'rows': rows})
        return sections

    def _sections_resources(self, event):
        sections = []
        equipment_rows, material_rows = [], []
        for group in self._export_groups(event):
            for item in group.equipment.all():
                equipment_rows.append([
                    group.name, item.equipment_type.name, item.required_qty,
                    item.available_qty, item.shortage_qty,
                    item.get_supply_source_display(),
                    item.supply_center.name if item.supply_center else '—',
                    item.get_status_display()])
            for item in group.materials.all():
                material_rows.append([
                    group.name, item.material.name,
                    item.material_version.version_no if item.material_version else '—',
                    item.access_level or '—', item.notes or '—'])
        sections.append({'key': 'equipment', 'heading': 'تجهيزات المجموعات',
                         'headers': ['المجموعة', 'التجهيز', 'المطلوب', 'المتاح',
                                     'العجز', 'مصدر التوفير', 'مركز التوفير', 'الحالة'],
                         'rows': equipment_rows})
        sections.append({'key': 'materials', 'heading': 'المواد العلمية',
                         'headers': ['المجموعة', 'المادة', 'الإصدار',
                                     'صلاحية الاطلاع', 'ملاحظات'],
                         'rows': material_rows})
        return sections

    def _sections_costs(self, event):
        sections = []
        costs = event.costs.select_related('group').order_by('cost_item')
        sections.append({
            'key': 'costs', 'heading': 'بنود التكلفة',
            'headers': ['البند', 'المجموعة', 'الكمية', 'تكلفة الوحدة',
                        'الإجمالي التقديري', 'الفعلي', 'العملة', 'ملاحظات'],
            'rows': [[cost.get_cost_item_display(),
                      cost.group.name if cost.group else 'الحدث',
                      cost.quantity, cost.unit_cost, cost.estimated_total,
                      cost.actual_cost, cost.currency, cost.notes or '—']
                     for cost in costs],
            'footer': f'الإجمالي التقديري: {event.total_estimated_cost} · '
                      f'الإجمالي الفعلي: {event.total_actual_cost}',
        })
        return sections

    def _sections_nominations(self, event):
        sections = []
        unit_names = {unit.org_unit_code: unit.org_unit_name
                      for unit in event.target_units.all()}
        sections.append({
            'key': 'requests', 'heading': 'طلبات الترشيح',
            'headers': ['الوحدة', 'الحصة', 'مؤكد', 'مفوّض', 'متبقي',
                        'آخر موعد', 'الحالة', 'المدير'],
            'rows': [[row.org_unit_name, row.requested_count, row.confirmed_count,
                      row.delegated_count, row.remaining_count,
                      pdf_datetime(row.deadline), row.get_status_display(),
                      row.manager_name or '—']
                     for row in event.nomination_requests
                     .select_related('target_unit').order_by('org_unit_code')],
        })
        sections.append({
            'key': 'delegations', 'heading': 'تفويض الترشيح',
            'headers': ['من وحدة', 'إلى وحدة', 'المدير المفوض', 'العدد',
                        'آخر موعد', 'الحالة', 'ملاحظات'],
            'rows': [[unit_names.get(row.from_org_unit_code) or row.from_org_unit_code,
                      row.to_org_unit_name or row.to_org_unit_code,
                      row.to_manager_name or '—', row.delegated_count,
                      pdf_datetime(row.deadline),
                      'نشط' if row.status == 'Active' else 'مسحوب',
                      row.notes or '—']
                     for row in event.delegations.order_by('-created_at')],
        })
        sections.append({
            'key': 'people', 'heading': 'قائمة المرشحين',
            'headers': ['الموظف', 'رقم الملف', 'الوظيفة', 'الوحدة',
                        'المجموعة', 'الحالة'],
            'rows': [[item.employee_name, item.employee_file_number,
                      item.job_title or '—', item.org_unit_name or '—',
                      item.group.name, item.get_status_display()]
                     for item in event.nominations
                     .select_related('group', 'target_unit').order_by('group', '-created_at')],
        })
        apology_rows = []
        for item in event.apologies.select_related(
                'nomination', 'nomination__group').order_by('-created_at'):
            apology_rows.append([
                item.nomination.employee_name, item.nomination.employee_file_number,
                item.nomination.group.name, item.get_type_display(),
                APOLOGY_REASON_LABELS.get(item.reason, item.reason),
                item.notes or '—',
                f"{item.substitute_name} ({item.substitute_file_number})"
                if item.substitute_name else '—',
                item.get_status_display()])
        sections.append({'key': 'apologies', 'heading': 'طلبات الاعتذار والاستبدال',
                         'headers': ['الموظف', 'رقم الملف', 'المجموعة', 'النوع',
                                     'السبب', 'ملاحظات', 'البديل', 'الحالة'],
                         'rows': apology_rows})
        return sections

    def _sections_operations(self, event):
        sections = []
        groups = list(self._export_groups(event))
        readiness_rows = []
        for group in groups:
            ready = getattr(group, 'readiness', None)
            if ready:
                hall_state = 'جاهز' if ready.hall_ready else 'غير جاهز'
                equipment_state = 'جاهز' if ready.equipment_ready else 'غير جاهز'
                trainer_state = 'جاهزون' if ready.trainer_ready else 'غير جاهزين'
                notes = ready.notes or '—'
                confirmed = pdf_datetime(ready.confirmed_at) if ready.confirmed_at else '—'
                confirmed_by = ready.confirmed_by or '—'
            else:
                hall_state = equipment_state = trainer_state = '—'
                notes = confirmed = confirmed_by = '—'
            readiness_rows.append([
                group.name, hall_state, equipment_state, trainer_state,
                notes, confirmed, confirmed_by])
        sections.append({'key': 'readiness', 'heading': 'جاهزية المجموعات',
                         'headers': ['المجموعة', 'القاعة', 'التجهيزات', 'المدربون',
                                     'ملاحظات', 'آخر تأكيد', 'أكّدها'],
                         'rows': readiness_rows})
        sections.append({'key': 'issues', 'heading': 'المشكلات التشغيلية',
                         'headers': ['المجموعة', 'التصنيف', 'الوصف', 'الحالة',
                                     'الحل', 'أُبلغ عنها', 'التاريخ'],
                         'rows': [[issue.group.name, issue.get_category_display(),
                                   issue.description, issue.get_status_display(),
                                   issue.resolution or '—', issue.reported_by or '—',
                                   pdf_datetime(issue.created_at)]
                                  for issue in GroupIssue.objects
                                  .filter(group__event=event)
                                  .select_related('group').order_by('-created_at')]})
        completion_rows = []
        for group in groups:
            report = getattr(group, 'completion_report', None)
            completion_rows.append([
                group.name,
                report.trainees_count if report else 0,
                report.actual_hours if report else 0,
                f"{report.attendance_percent}%" if report else '—',
                (f'{report.submitted_by} — {pdf_datetime(report.submitted_at)}'
                 if report and report.submitted_at else '—'),
                report.notes or '—' if report else '—'])
        sections.append({'key': 'completion', 'heading': 'تقارير الإتمام',
                         'headers': ['المجموعة', 'المتدربون', 'الساعات الفعلية',
                                     'نسبة الحضور', 'أُرسل بواسطة', 'ملاحظات'],
                         'rows': completion_rows})
        sections.append({'key': 'attendance', 'heading': 'تسجيل الحضور',
                         'headers': ['المجموعة', 'الفترة', 'المؤكد', 'الأيام'],
                         'rows': [[group.name,
                                   f'{_export_date(group.start_date)} — {_export_date(group.end_date)}',
                                   group.confirmed_total, group.days_total]
                                  for group in groups]})
        return sections

    def _sections_results(self, event):
        sections = []
        sections.append({
            'key': 'certificates', 'heading': 'مجموعات إصدار الشهادات',
            'headers': ['المجموعة', 'الكود', 'السعة', 'الفترة'],
            'rows': [[group.name, group.code, group.capacity,
                      f'{_export_date(group.start_date)} — {_export_date(group.end_date)}']
                     for group in self._export_groups(event)],
        })
        sections.append({
            'key': 'results', 'heading': 'نتائج المتدربين',
            'headers': ['الموظف', 'رقم الملف', 'الوحدة', 'المجموعة',
                        'نسبة الحضور %', 'الدرجة', 'النتيجة', 'الاعتماد'],
            'rows': [[result.employee_name, result.employee_file_number,
                      result.org_unit_name or '—', result.group.name,
                      result.attendance_percent, result.final_score,
                      result.status_label,
                      'معتمد' if result.approved else 'قيد المراجعة']
                     for result in employee_search(self.request, active_results(event.results))
                     .select_related('group').order_by('group', 'employee_name')],
        })
        sections.append({
            'key': 'tests', 'heading': 'الاختبارات',
            'headers': ['الاختبار', 'المجموعة', 'النوع', 'التاريخ',
                        'العظمى', 'النجاح', 'الوزن'],
            'rows': [[test.name, test.group.name, test.get_test_type_display(),
                      _export_date(test.test_date), test.max_score,
                      test.pass_score, test.weight]
                     for test in AssessmentTest.objects.filter(group__event=event)
                     .select_related('group').order_by('group', 'test_date', 'name')],
        })
        sections.append({
            'key': 'issued_certificates', 'heading': 'الشهادات الصادرة',
            'headers': ['رقم الشهادة', 'الموظف', 'رقم الملف', 'المجموعة',
                        'النوع', 'الإصدار', 'الحالة'],
            'rows': [[cert.code, cert.employee_name, cert.employee_file_number,
                      cert.group.name if cert.group else '—',
                      cert.get_type_display(), _export_date(cert.issued_at),
                      'ملغاة' if cert.revoked else 'سارية']
                     for cert in employee_search(self.request, Certificate.objects.filter(group__event=event))
                     .exclude(group__status=Statuses.CANCELLED)
                     .select_related('group').order_by('-issued_at')],
        })
        return sections

    def _sections_evaluations(self, event):
        sections = []
        audience_labels = EVALUATION_AUDIENCE_LABELS
        sections.append({
            'key': 'eval-links', 'heading': 'استبيانات التقييم المرتبطة',
            'headers': ['الاستبيان', 'الجمهور', 'يفتح', 'يغلق', 'نشط'],
            'rows': [[link.template.name,
                      audience_labels.get(link.audience, link.audience),
                      pdf_datetime(link.opens_at), pdf_datetime(link.closes_at),
                      'نعم' if link.active else 'لا']
                     for link in event.evaluation_links
                     .select_related('template').order_by('template__name')],
        })
        type_labels = dict(EVALUATION_TYPES)
        sections.append({
            'key': 'eval-summary', 'heading': 'ملخص نتائج الاستبيانات',
            'headers': ['الاستبيان', 'النوع', 'الردود', 'المتوسط'],
            'rows': [[item['template__name'],
                      type_labels.get(item['template__type'], item['template__type']),
                      item['responses'], item['average']]
                     for item in EvaluationResponse.objects.filter(event=event)
                     .values('template__name', 'template__type')
                     .annotate(responses=Count('id', distinct=True),
                               average=Avg('answers__number_value'))
                     .order_by('-responses')],
        })
        return sections

    def _sections_history(self, event):
        sections = []
        sections.append({
            'key': 'readiness-check', 'heading': 'فحص الجاهزية',
            'headers': ['البند', 'الحالة', 'الملاحظة'],
            'rows': [[item['label'],
                      {'ok': 'مطابق', 'warn': 'تنبيه'}.get(item['state'], 'غير مطابق'),
                      item['note'] or '—'] for item in readiness(event)],
        })
        sections.append({
            'key': 'history-log', 'heading': 'سجل الإجراءات',
            'headers': ['التاريخ', 'المنفذ', 'من حالة', 'إلى حالة', 'السبب'],
            'rows': [[pdf_datetime(row.at), row.actor or '—',
                      row.from_status_label or '—', row.to_status_label,
                      row.reason or '—']
                     for row in event.history.order_by('at')],
        })
        sections.append({
            'key': 'change-requests', 'heading': 'طلبات تعديل الحدث',
            'headers': ['السبب', 'البداية المقترحة', 'النهاية المقترحة', 'العدد',
                        'الحالة', 'مقدم الطلب', 'البت'],
            'rows': [[change.reason, _export_date(change.start_date),
                      _export_date(change.end_date),
                      change.target_count if change.target_count is not None else '—',
                      change.get_status_display(), change.requested_by or '—',
                      (f'{change.approved_by} — {pdf_datetime(change.approved_at)}'
                       if change.approved_at else '—')]
                     for change in event.change_requests.order_by('-created_at')],
        })
        return sections

    def _export_workspace(self, request, export):
        event = self.get_event()
        tab = self._active_tab()
        only = (request.GET.get('table') or '').strip() or None
        group_raw = (request.GET.get('group') or '').strip()
        group_id = int(group_raw) if group_raw.isdigit() else None
        sections = self._workspace_sections(event, tab, only=only, group_id=group_id)
        total = 0
        for section in sections:
            rows = section.get('rows') or []
            total += len(rows)
            if len(rows) > WORKSPACE_EXPORT_LIMIT:
                section['rows'] = rows[:WORKSPACE_EXPORT_LIMIT]
                section['footer'] = f'عرض أول {WORKSPACE_EXPORT_LIMIT} صف من {len(rows)}'
        section_label = (sections[0].get('heading') if only and sections
                         else EVENT_TAB_LABELS.get(tab, tab))
        audit(actor=request.user, action='Export', module='training',
              entity='TrainingEvent', entity_id=event.pk,
              details=f'{event.code} · {section_label} · {export} · {total} صف',
              request=request)
        title = f'{event.name} — {section_label}'
        stamp = timezone.localtime().strftime('%Y%m%d-%H%M')
        base = f'event-{event.code}-{tab}-{only or "all"}-{stamp}'
        if export == 'pdf':
            pdf_sections = [{'heading': section.get('heading'),
                             'table': {'headers': section.get('headers') or [],
                                       'rows': section.get('rows') or [],
                                       'footer': section.get('footer', '')}}
                            for section in sections if section.get('rows')]
            filters = [{'label': 'التبويب', 'value': EVENT_TAB_LABELS.get(tab, tab)}]
            if only and sections:
                filters.append({'label': 'الجدول', 'value': section_label})
            return pdf_response(
                filename=f'{base}.pdf', title=title,
                subtitle=f'{event.code} · {event.program.name}',
                wide=any(len(section.get('headers') or []) > 6 for section in sections),
                sections=pdf_sections,
                filters=filters,
                record_count=total,
                report_date=timezone.localtime().strftime('%Y-%m-%d'),
                generated_by=user_display_name(request.user))
        if export == 'xlsx':
            return export_xlsx_sections(base, title, sections)
        return export_csv_sections(base, title, sections)

    def post(self, request, pk):
        event = get_object_or_404(TrainingEvent, pk=pk)
        if not event_in_scope(request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        action = request.POST.get('action', '')
        if action in {'approve-apology', 'reject-apology'}:
            return self._review_apology(request, event, action)
        if action == 'add-apology':
            return self._add_apology(request, event)
        if action in {'add-nomination', 'nomination-confirm', 'nomination-cancel'}:
            return self._nomination_ops(request, event, action)
        if action == 'undo':
            return self._undo_transition(request, event)
        if action in {'create-delegation', 'revoke-delegation'}:
            return self._event_delegation(request, event, action)
        if action == 'materials-from-program':
            return self._schedule_ops(request, event, action)
        if action in {'request-change', 'approve-change', 'reject-change'}:
            return self._change_request(request, event, action)
        if action in {'save-readiness', 'add-issue', 'resolve-issue', 'submit-completion'}:
            return self._group_ops(request, event, action)
        if action in {'submit', 'approve', 'return', 'open-nominations', 'close-nominations', 'start',
                      'submit-results', 'approve-results', 'return-results', 'close', 'reopen',
                      'cancel'}:
            return self._transition(request, event, action)
        return self._add_item(request, event, action)



    def _event_delegation(self, request, event, action):
        if not request.user.has_cap(Caps.TRAINING_NOMINATIONS):
            raise PermissionDenied('لا تملك صلاحية إدارة تفويضات الترشيح.')
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=nominations"
        if action == 'revoke-delegation':
            delegation = get_object_or_404(NominationDelegation, pk=request.POST.get('delegation'), event=event)
            if delegation.status != Statuses.ACTIVE:
                messages.info(request, 'التفويض غير نشط بالفعل.')
                return redirect(back)
            delegation.status = 'Revoked'
            delegation.save(update_fields=['status'])
            audit(actor=request.user, action='Revoke', module='training', entity='NominationDelegation',
                  entity_id=delegation.pk,
                  details=f'{event.code} · {delegation.from_org_unit_code} → {delegation.to_org_unit_code}',
                  request=request)
            manager = User.objects.filter(employee_file_number=delegation.to_manager_file_number, is_active=True).first()
            if manager:
                complete_notifications('NominationDelegation', delegation.pk)
                notify(manager, f'سحب تفويض ترشيح: {event.name}',
                       f'{event.code} · سُحب التفويض الممنوح لوحدتك.', back, category='Action',
                       module='training', subject_type='NominationDelegation', subject_id=delegation.pk)
            messages.success(request, 'تم سحب التفويض.')
            return redirect(back)

        from_code = request.POST.get('from_org_unit', '').strip()
        to_code = request.POST.get('to_org_unit', '').strip()
        target = event.target_units.filter(org_unit_code=from_code).first()
        if target is None:
            messages.error(request, 'الوحدة الأصلية غير مستهدفة في هذا الحدث.')
            return redirect(back)
        if not request.user.in_org_scope(from_code):
            raise PermissionDenied('هذه الوحدة خارج نطاق صلاحيتك التنظيمية.')
        if not to_code:
            messages.error(request, 'الوحدة المفوض إليها مطلوبة.')
            return redirect(back)
        if to_code == from_code:
            messages.error(request, 'لا يمكن تفويض الوحدة إلى نفسها.')
            return redirect(back)
        to_unit = OrgUnit.objects.filter(code=to_code, is_active=True).first()
        if to_unit is None:
            messages.error(request, 'الوحدة المفوض إليها غير موجودة أو غير نشطة.')
            return redirect(back)
        try:
            count = int(request.POST.get('delegated_count', '0'))
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            messages.error(request, 'العدد المفوض يجب أن يكون أكبر من صفر.')
            return redirect(back)
        confirmed = Nomination.objects.filter(
            event=event, target_unit=target, status='Confirmed').count()
        allocated = event.delegations.filter(
            from_org_unit_code=from_code, status=Statuses.ACTIVE,
        ).aggregate(total=Sum('delegated_count'))['total'] or 0
        if confirmed + allocated + count > target.required_count:
            messages.error(
                request,
                f'غير مسموح بالتفويض: مجموع الترشيحات والحصص المفوضة سيتجاوز الحصة الأصلية '
                f'للوحدة {target.org_unit_name}.')
            return redirect(back)
        manager_file = request.POST.get('to_manager_file_number', '').strip()
        manager = Employee.objects.filter(file_number=manager_file).first() if manager_file else None
        deadline = parse_datetime(request.POST.get('deadline', '').strip())
        if deadline and timezone.is_naive(deadline):
            deadline = timezone.make_aware(deadline)
        delegation = NominationDelegation.objects.create(
            event=event, from_org_unit_code=from_code,
            from_manager_file_number=request.user.employee_file_number,
            from_manager_name=request.user.display_name,
            to_org_unit_code=to_code, to_org_unit_name=to_unit.name,
            to_manager_file_number=(manager.file_number if manager else manager_file),
            to_manager_name=(manager.full_name if manager else request.POST.get('to_manager_name', '')),
            delegated_count=count, deadline=deadline,
            notes=request.POST.get('notes', '').strip()[:400], status=Statuses.ACTIVE,
        )
        audit(actor=request.user, action='Create', module='training', entity='NominationDelegation',
              entity_id=delegation.pk,
              details=f'{event.code} · {from_code} → {to_code} · {count}', request=request)
        manager_user = User.objects.filter(employee_file_number=delegation.to_manager_file_number, is_active=True).first()
        if manager_user:
            notify(manager_user, f'تفويض ترشيح جديد: {event.name}',
                   f'{event.code} · تم تفويض وحدتك بترشيح {count} موظف.',
                   back, category='Action', module='training',
                   subject_type='NominationDelegation', subject_id=delegation.pk,
                   required_action='ترشيح الموظفين من وحدتك')
        messages.success(request, 'تم إنشاء التفويض.')
        return redirect(back)

    def _schedule_ops(self, request, event, action):
        if not request.user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS):
            raise PermissionDenied('لا تملك صلاحية إدارة جدول الحدث.')
        blocker = event_item_mutation_error(event)
        if blocker:
            messages.error(request, blocker)
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=resources")
        if action == 'materials-from-program':
            group = get_object_or_404(event.groups.all(), pk=request.POST.get('group'))
            with transaction.atomic():
                event = (TrainingEvent.objects.select_for_update()
                         .select_related('program').get(pk=event.pk))
                group = EventGroup.objects.select_for_update().get(pk=group.pk)
                blocker = event_item_mutation_error(event)
                if blocker:
                    messages.error(request, blocker)
                    return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=resources")
                versions = (event.program.material_versions
                            .filter(status=Statuses.APPROVED)
                            .select_related('material')
                            .order_by('-issue_date', '-pk'))
                existing = set(group.materials.values_list('material_id', flat=True))
                added = 0
                for version in versions:
                    # أحدث إصدار معتمد فقط لكل مادة.
                    if version.material_id in existing:
                        continue
                    GroupMaterial.objects.create(
                        group=group, material=version.material, material_version=version,
                    )
                    existing.add(version.material_id)
                    added += 1
                audit(actor=request.user, action='MaterialsFromProgram', module='training',
                      entity='GroupMaterial', entity_id=group.pk,
                      details=f'{event.code} · {group.name} · {added}', request=request)
            messages.success(request, f'تمت إضافة {added} مادة من البرنامج.' if added
                             else 'كل مواد البرنامج مضافة بالفعل للمجموعة.')
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=resources")
        raise Http404('إجراء الجدول غير معروف.')

    def _change_request(self, request, event, action):
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=history"
        if action == 'request-change':
            if not request.user.has_cap(Caps.TRAINING_EVENTS):
                raise PermissionDenied('لا تملك صلاحية طلب تعديل الحدث.')
            if event.status in {Statuses.DRAFT, Statuses.CANCELLED}:
                messages.error(request, 'طلبات التعديل تكون للحدث المعتمد فقط.')
                return redirect(back)
            reason = request.POST.get('reason', '').strip()
            if not reason:
                messages.error(request, 'سبب التعديل مطلوب.')
                return redirect(back)
            raw_start = (request.POST.get('start_date') or '').strip()
            raw_end = (request.POST.get('end_date') or '').strip()
            try:
                start_date = parse_date(raw_start) if raw_start else event.start_date
                end_date = parse_date(raw_end) if raw_end else event.end_date
            except (ValueError, TypeError):
                start_date = end_date = None
            if not start_date or not end_date:
                messages.error(request, 'تاريخ البداية أو النهاية غير صحيح.')
                return redirect(back)
            if end_date < start_date:
                messages.error(request, 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.')
                return redirect(back)
            raw_target = (request.POST.get('target_count') or '').strip()
            if raw_target == '':
                target_count = event.target_count
            else:
                try:
                    target_count = int(raw_target)
                except ValueError:
                    messages.error(request, 'العدد المستهدف يجب أن يكون رقمًا صحيحًا.')
                    return redirect(back)
            with transaction.atomic():
                event = (TrainingEvent.objects.select_for_update()
                         .select_related('program').get(pk=event.pk))
                if event.change_requests.filter(status=Statuses.PENDING_APPROVAL).exists():
                    messages.error(
                        request, 'يوجد طلب تعديل معلّق لهذا الحدث؛ انتظر البت فيه قبل إرسال طلب جديد.')
                    return redirect(back)
                error = event_change_error(event, start_date, end_date, target_count)
                if error:
                    messages.error(request, error)
                    return redirect(back)
                EventChangeRequest.objects.create(
                    event=event, reason=reason[:2000],
                    previous_data={'start_date': str(event.start_date), 'end_date': str(event.end_date),
                                   'target_count': event.target_count},
                    new_data={'start_date': str(start_date), 'end_date': str(end_date),
                              'target_count': int(target_count)},
                    requested_by=request.user.username, status=Statuses.PENDING_APPROVAL,
                    start_date=start_date, end_date=end_date, target_count=int(target_count),
                )
                notify_role('ApprovalOfficer', f'طلب تعديل حدث: {event.name}',
                            f'{event.code} · {reason}', back, category='Action', module='training',
                            subject_type='EventChangeRequest', subject_id=event.pk,
                            required_action='مراجعة طلب تعديل الحدث')
                audit(actor=request.user, action='EventChangeRequested', module='training',
                      entity='EventChangeRequest', entity_id=event.pk,
                      details=f'{event.code}: {reason}', request=request)
            messages.success(request, 'تم إرسال طلب التعديل للاعتماد.')
            return redirect(back)
        if not request.user.has_cap(Caps.TRAINING_APPROVE):
            raise PermissionDenied('لا تملك صلاحية البت في طلبات التعديل.')
        change = get_object_or_404(
            EventChangeRequest, pk=request.POST.get('change'), event=event)
        if change.status != Statuses.PENDING_APPROVAL:
            messages.error(request, 'تم البت في هذا الطلب بالفعل.')
            return redirect(back)
        if action == 'reject-change':
            reason = request.POST.get('reason', '').strip()
            if not reason:
                messages.error(request, 'سبب الرفض مطلوب.')
                return redirect(back)
            change.status = Statuses.REJECTED
            change.reason = f'{change.reason} | رفض: {reason}'[:2000]
            change.approved_by = request.user.username
            change.approved_at = timezone.now()
            change.save(update_fields=['status', 'reason', 'approved_by', 'approved_at'])
            complete_notifications('EventChangeRequest', event.pk)
            audit(actor=request.user, action='EventChangeRejected', module='training',
                  entity='EventChangeRequest', entity_id=change.pk,
                  details=f'{event.code}: {reason}', request=request, severity='warning')
            messages.success(request, 'تم رفض طلب التعديل.')
            return redirect(back)
        with transaction.atomic():
            event = (TrainingEvent.objects.select_for_update()
                     .select_related('program', 'plan_item__plan').get(pk=event.pk))
            change = EventChangeRequest.objects.select_for_update().get(pk=change.pk)
            if change.status != Statuses.PENDING_APPROVAL:
                messages.error(request, 'تم البت في هذا الطلب بالفعل.')
                return redirect(back)
            if event.status == Statuses.CANCELLED:
                messages.error(request, 'لا يمكن تعديل حدث ملغي.')
                return redirect(back)
            item = None
            if event.plan_item_id:
                item = (TrainingPlanItem.objects.select_for_update()
                        .select_related('plan', 'program').get(pk=event.plan_item_id))
            start_date = change.start_date or event.start_date
            end_date = change.end_date or event.end_date
            target_count = change.target_count if change.target_count is not None else event.target_count
            error = event_change_error(event, start_date, end_date, target_count, item=item)
            if error:
                messages.error(request, error)
                return redirect(back)
            event.start_date = start_date
            event.end_date = end_date
            event.target_count = target_count
            event.save(update_fields=['start_date', 'end_date', 'target_count'])
            change.status = Statuses.APPROVED
            change.approved_by = request.user.username
            change.approved_at = timezone.now()
            change.save(update_fields=['status', 'approved_by', 'approved_at'])
            for other in EventChangeRequest.objects.filter(
                    event=event, status=Statuses.PENDING_APPROVAL).exclude(pk=change.pk):
                other.status = Statuses.REJECTED
                other.reason = f'{other.reason} | رفض تلقائي: اعتماد طلب تعديل آخر'[:2000]
                other.approved_by = request.user.username
                other.approved_at = timezone.now()
                other.save(update_fields=['status', 'reason', 'approved_by', 'approved_at'])
            complete_notifications('EventChangeRequest', event.pk)
            _record_event_state(event, request.user.username,
                                from_status=event.status, to_status=event.status,
                                reason=f'اعتماد تعديل: {change.reason}'[:500])
            if item:
                TrainingPlanItem.refresh_many([item], persist=True)
        audit(actor=request.user, action='EventChangeApproved', module='training',
              entity='EventChangeRequest', entity_id=change.pk,
              details=f'{event.code}: {change.reason}', request=request)
        messages.success(request, 'تم اعتماد التعديل وتحديث بيانات الحدث.')
        return redirect(back)

    def _group_ops(self, request, event, action):
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=operations"
        apply_group_ops(request, event, action)
        return redirect(back)

    @transaction.atomic
    def _nomination_ops(self, request, event, action):
        if not request.user.has_cap(Caps.TRAINING_NOMINATIONS):
            raise PermissionDenied
        event = TrainingEvent.objects.select_for_update().get(pk=event.pk)
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=nominations"
        if event.status not in {Statuses.OPEN_NOMINATION, Statuses.APPROVED}:
            messages.error(request, 'لا يمكن تعديل الترشيحات إلا في مرحلة فتح الترشيحات.')
            return redirect(back)

        if action == 'add-nomination':
            group = get_object_or_404(EventGroup, pk=request.POST.get('group'), event=event)
            file_number = request.POST.get('employee_file_number', '').strip()
            employee = Employee.objects.filter(file_number=file_number, service_status='Active').first()
            if not employee:
                messages.error(request, 'الموظف غير موجود أو غير نشط في بيانات SAP.')
                return redirect(back)
            target_unit = None
            if request.POST.get('target_unit'):
                target_unit = event.target_units.filter(pk=request.POST.get('target_unit')).first()
            if target_unit is None:
                target_unit = event.target_units.filter(org_unit_code=employee.org_unit_code).first()
            quota_error = GroupTargetAllocation.quota_error(group, target_unit)
            if quota_error:
                messages.error(request, quota_error)
                return redirect(back)
            existing = Nomination.objects.filter(
                event=event, employee_file_number=employee.file_number).first()
            if existing and existing.status != 'Cancelled':
                messages.error(request, 'الموظف مرشح بالفعل في هذا الحدث.')
                return redirect(back)
            confirmed = event.nominations.filter(group=group, status='Confirmed').count()
            status = 'Waitlist' if confirmed >= group.capacity else 'Confirmed'
            fields = {
                'group': group, 'target_unit': target_unit,
                'employee_name': employee.full_name, 'job_title': employee.job_title,
                'org_unit_code': employee.org_unit_code, 'org_unit_name': employee.org_unit_name,
                'status': status, 'is_waitlist': status == 'Waitlist',
                'confirmed_at': timezone.now() if status == 'Confirmed' else None,
                'nominated_by': request.user.username,
            }
            if existing:
                for name, value in fields.items():
                    setattr(existing, name, value)
                existing.save(update_fields=list(fields))
                nomination = existing
            else:
                nomination = Nomination.objects.create(
                    event=event, employee_file_number=employee.file_number, **fields)
            employee_user = User.objects.filter(employee_file_number=employee.file_number).first()
            if employee_user:
                notify(employee_user, f'ترشيح تدريبي: {event.name}',
                       f'{event.code} · {group.name} · {event.start_date:%d/%m/%Y}',
                       reverse('training:my_nominations'), category='Info', module='training',
                       subject_type='Nomination', subject_id=nomination.pk)
            audit(actor=request.user, action='NominationCreated', module='training', entity='Nomination',
                  entity_id=nomination.pk,
                  details=f'{event.code}: {employee.full_name} · {group.name} · {status}',
                  request=request)
            messages.success(
                request, f'تم ترشيح {employee.full_name}'
                         + (' إلى قائمة الانتظار.' if status == 'Waitlist' else '.'))
            return redirect(back)

        nomination = get_object_or_404(Nomination, pk=request.POST.get('nomination'), event=event)
        if action == 'nomination-confirm':
            quota_error = GroupTargetAllocation.quota_error(nomination.group, nomination.target_unit, nomination.pk)
            if quota_error:
                messages.error(request, quota_error)
                return redirect(back)
            if nomination.status in {'Cancelled', 'Apology'}:
                messages.error(request, 'لا يمكن تأكيد ترشيح ملغى أو معتذر.')
            elif nomination.group.nominations.filter(status='Confirmed').exclude(
                    pk=nomination.pk).count() >= nomination.group.capacity:
                messages.error(request, 'سعة المجموعة مكتملة؛ انقله إلى قائمة الانتظار.')
            else:
                _update_nomination_status(nomination, 'Confirmed',
                                          actor=request.user, event=event, request=request)
        elif action == 'nomination-cancel':
            if nomination.status == 'Cancelled':
                messages.error(request, 'الترشيح ملغى بالفعل.')
            else:
                _update_nomination_status(nomination, 'Cancelled',
                                          actor=request.user, event=event, request=request)
        return redirect(back)

    def _add_apology(self, request, event):
        """تسجيل طلب اعتذار/استبدال من صفحة الحدث — يمر بنفس دورة الاعتماد."""
        if not (request.user.has_cap(Caps.TRAINING_NOMINATIONS)
                or request.user.has_cap(Caps.TRAINING_APPROVE)):
            raise PermissionDenied('لا تملك صلاحية تسجيل طلبات الاعتذار.')
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=nominations&section=apologies"
        nomination = get_object_or_404(
            Nomination.objects.select_related('group'),
            pk=request.POST.get('nomination'), event=event)
        if nomination.status in CLOSED_NOMINATION_STATUSES:
            messages.error(request, 'لا يمكن تسجيل اعتذار لهذا الترشيح في حالته الحالية.')
            return redirect(back)
        if event.status in APOLOGY_BLOCKED_EVENT_STATUSES:
            messages.error(request, 'لا يمكن تسجيل اعتذار بعد انتهاء الحدث أو إغلاقه أو إلغائه.')
            return redirect(back)
        if nomination.apologies.filter(status=Statuses.PENDING_APPROVAL).exists():
            messages.error(request, 'يوجد طلب اعتذار قيد المراجعة لهذا الترشيح.')
            return redirect(back)
        apology_type = request.POST.get('type', 'Apology')
        if apology_type not in {'Apology', 'Substitution'}:
            apology_type = 'Apology'
        reason = request.POST.get('reason', 'Other')
        if reason not in APOLOGY_REASON_LABELS:
            reason = 'Other'
        notes = request.POST.get('notes', '').strip()[:500]
        substitute_file = ''
        substitute_name = ''
        if apology_type == 'Substitution':
            substitute_file = request.POST.get('substitute_file_number', '').strip()
            if not substitute_file:
                messages.error(request, 'رقم ملف البديل مطلوب لطلب الاستبدال.')
                return redirect(back)
            if substitute_file == nomination.employee_file_number:
                messages.error(request, 'لا يمكن أن يكون البديل نفس الموظف.')
                return redirect(back)
            substitute = Employee.objects.filter(file_number=substitute_file).first()
            if not substitute:
                messages.error(request, 'الموظف البديل غير موجود في بيانات SAP.')
                return redirect(back)
            if substitute.service_status != 'Active':
                messages.error(request, 'الموظف البديل غير نشط في بيانات SAP.')
                return redirect(back)
            if Nomination.objects.filter(
                    event=event, employee_file_number=substitute_file,
            ).exclude(status='Cancelled').exists():
                messages.error(request, 'الموظف البديل مرشح بالفعل في نفس الحدث.')
                return redirect(back)
            substitute_name = substitute.full_name
        apology = NominationApology.objects.create(
            event=event, nomination=nomination, type=apology_type, reason=reason,
            notes=notes, substitute_file_number=substitute_file,
            substitute_name=substitute_name)
        notify_role('TrainingPlanner', f'طلب اعتذار بانتظار المراجعة: {nomination.employee_name}',
                    f'{event.code} · {nomination.group.name} · {APOLOGY_REASON_LABELS[reason]}',
                    reverse('training:event_detail', args=[event.pk]), category='Action',
                    module='training', subject_type='NominationApology', subject_id=apology.pk,
                    required_action='مراجعة طلب الاعتذار')
        audit(actor=request.user, action='NominationApologyRequested', module='training',
              entity='NominationApology', entity_id=apology.pk,
              details=(f'{event.code}: {nomination.employee_name} · '
                       f'{APOLOGY_REASON_LABELS[reason]} · {apology_type}'),
              request=request)
        messages.success(request, 'تم تسجيل طلب الاعتذار وهو بانتظار الاعتماد.')
        return redirect(back)

    def _review_apology(self, request, event, action):
        if not request.user.has_cap(Caps.TRAINING_APPROVE):
            raise PermissionDenied('لا تملك صلاحية البت في طلبات الاعتذار.')
        back = f"{reverse('training:event_detail', args=[event.pk])}?tab=nominations"
        if event.status in APOLOGY_BLOCKED_EVENT_STATUSES:
            messages.error(request, 'لا يمكن البت في الطلبات بعد انتهاء الحدث أو إغلاقه أو إلغائه.')
            return redirect(back)
        rejection_reason = request.POST.get('reason', '').strip()
        if action == 'reject-apology' and not rejection_reason:
            messages.error(request, 'سبب الرفض مطلوب.')
            return redirect(back)
        apology_id = request.POST.get('apology')
        with transaction.atomic():
            event = _lock_group_context(event)
            if event.status in APOLOGY_BLOCKED_EVENT_STATUSES:
                messages.error(request, 'لا يمكن البت في الطلبات بعد انتهاء الحدث أو إغلاقه أو إلغائه.')
                return redirect(back)
            apology = get_object_or_404(
                NominationApology.objects.select_for_update()
                .select_related('nomination', 'nomination__group'),
                pk=apology_id, event=event,
            )
            if apology.status != Statuses.PENDING_APPROVAL:
                messages.error(request, 'تم البت في هذا الطلب بالفعل.')
                return redirect(back)
            original = apology.nomination
            if action == 'reject-apology':
                apology.status = Statuses.REJECTED
                apology.decided_by = request.user.username
                apology.decided_at = timezone.now()
                apology.notes = f'{apology.notes} | رفض: {rejection_reason}'.strip(' |')[:500]
                apology.save(update_fields=['status', 'decided_by', 'decided_at', 'notes'])
                complete_notifications('NominationApology', apology.pk)
                nominee_user = User.objects.filter(
                    employee_file_number=original.employee_file_number).first()
                if nominee_user:
                    notify(nominee_user, f'رفض طلب الاعتذار: {event.name}', rejection_reason,
                           reverse('training:my_nominations'), category='Warning', module='training',
                           subject_type='NominationApology', subject_id=apology.pk)
                audit(actor=request.user, action='NominationApologyRejected', module='training',
                      entity='NominationApology', entity_id=apology.pk,
                      details=f'{event.code}: {original.employee_name} ? {rejection_reason}',
                      request=request, severity='warning')
                messages.success(request, 'تم رفض طلب الاعتذار وإشعار مقدم الطلب.')
                return redirect(back)
            original = Nomination.objects.select_for_update().get(pk=original.pk)
            group = EventGroup.objects.select_for_update().get(pk=original.group_id)
            original.group = group
            if original.status != 'Confirmed':
                messages.error(request, 'لم يعد الترشيح مؤكدًا؛ لا يمكن اعتماد الاعتذار.')
                return redirect(back)
            substitute = None
            substitute_target = original.target_unit
            if apology.substitute_file_number:
                substitute_file = apology.substitute_file_number
                if substitute_file == original.employee_file_number:
                    messages.error(request, 'لا يمكن أن يكون البديل نفس الموظف.')
                    return redirect(back)
                substitute = Employee.objects.filter(file_number=substitute_file).first()
                if not substitute:
                    messages.error(request, 'الموظف البديل غير موجود في بيانات SAP.')
                    return redirect(back)
                if substitute.service_status != 'Active':
                    messages.error(request, 'الموظف البديل غير نشط في بيانات SAP.')
                    return redirect(back)
                if Nomination.objects.filter(
                        event=event, employee_file_number=substitute_file,
                ).exclude(status='Cancelled').exists():
                    messages.error(request, 'الموظف البديل مرشح بالفعل في نفس الحدث.')
                    return redirect(back)
                if Nomination.objects.filter(
                    employee_file_number=substitute_file,
                ).exclude(status='Cancelled').exclude(event=event).filter(
                    group__start_date__lte=group.end_date,
                    group__end_date__gte=group.start_date,
                ).exists():
                    messages.error(request, 'الموظف البديل مرشح في حدث آخر يتداخل مع فترة المجموعة.')
                    return redirect(back)
                substitute_target = (
                    event.target_units.filter(org_unit_code=substitute.org_unit_code).first()
                    or original.target_unit
                )
                quota_error = GroupTargetAllocation.quota_error(
                    group, substitute_target, exclude_nomination=original.pk)
                if quota_error:
                    messages.error(request, quota_error)
                    return redirect(back)
                confirmed = group.nominations.filter(status='Confirmed').exclude(
                    pk=original.pk).count()
                if confirmed >= group.capacity:
                    messages.error(request, 'لا يمكن اعتماد الاستبدال؛ المجموعة بلغت السعة القصوى.')
                    return redirect(back)
            original.status = 'Apology'
            original.is_waitlist = False
            original.apology_reason = APOLOGY_REASON_LABELS.get(apology.reason, apology.reason)[:400]
            original.save(update_fields=['status', 'is_waitlist', 'apology_reason'])
            purge_nomination_outcomes(original)
            if substitute is not None:
                replacement = Nomination.objects.create(
                    event=event, group=group, target_unit=substitute_target,
                    employee_file_number=substitute.file_number, employee_name=substitute.full_name,
                    job_title=substitute.job_title, org_unit_code=substitute.org_unit_code,
                    org_unit_name=substitute.org_unit_name, status='Confirmed',
                    confirmed_at=timezone.now(), original_nomination=original,
                    nominated_by=request.user.username,
                    notes=f'بديل عن {original.employee_name}'[:500],
                )
            else:
                replacement = None
            apology.status = Statuses.APPROVED
            apology.decided_by = request.user.username
            apology.decided_at = timezone.now()
            apology.save(update_fields=['status', 'decided_by', 'decided_at'])
            complete_notifications('NominationApology', apology.pk)
            if replacement is not None:
                replacement_user = User.objects.filter(
                    employee_file_number=substitute.file_number).first()
                if replacement_user:
                    notify(replacement_user, f'ترشيح جديد: {event.name}',
                           f'{event.code} · {replacement.group.name}',
                           reverse('training:my_nominations'), category='Info', module='training',
                           subject_type='Nomination', subject_id=replacement.pk)
            nominee_user = User.objects.filter(
                employee_file_number=original.employee_file_number).first()
            if nominee_user:
                notify(nominee_user, f'اعتماد الاعتذار: {event.name}',
                       f'{event.code} · {APOLOGY_REASON_LABELS.get(apology.reason, apology.reason)}',
                       reverse('training:my_nominations'), category='Info', module='training',
                       subject_type='NominationApology', subject_id=apology.pk)
            audit(actor=request.user, action='NominationApologyApproved', module='training',
                  entity='NominationApology', entity_id=apology.pk,
                  details=f'{event.code}: {original.employee_name} · {apology.get_type_display()}',
                  request=request)
        messages.success(request, 'تم اعتماد طلب الاعتذار وتحديث الترشيحات.')
        return redirect(back)

    def _undo_transition(self, request, event):
        """التراجع عن آخر انتقال مسجّل للحدث مع عكس آثاره الجانبية."""
        rule = event_undo_rule(event)
        if not rule:
            messages.error(request, 'لا يوجد إجراء قابل للتراجع في الحالة الحالية.')
            return redirect('training:event_detail', pk=event.pk)
        if not request.user.has_cap(rule['capability']):
            raise PermissionDenied('لا تملك صلاحية التراجع عن هذا الإجراء.')
        target = rule['target']
        reason = request.POST.get('reason', '').strip()
        if not reason:
            messages.error(request, 'سبب التراجع مطلوب لحفظ أثر القرار.')
            return redirect('training:event_detail', pk=event.pk)
        previous = event.status
        with transaction.atomic():
            event = TrainingEvent.objects.select_for_update().get(pk=event.pk)
            current = event_undo_rule(event)
            if not current or current['target'] != target:
                messages.error(request, 'تغيّرت حالة الحدث؛ أعد المحاولة.')
                return redirect('training:event_detail', pk=event.pk)
            previous = event.status
            blocker = self._undo_side_effects(event, previous, target)
            if blocker:
                messages.error(request, blocker)
                return redirect('training:event_detail', pk=event.pk)
            event.status = target
            event.save(update_fields=['status'])
            complete_notifications('TrainingEvent', event.pk)
            if previous == Statuses.OPEN_NOMINATION:
                for request_id in event.nomination_requests.values_list('pk', flat=True):
                    complete_notifications('NominationRequest', request_id)
            _record_event_state(
                event, request.user.username, reason=reason,
                from_status=previous, to_status=target)
            if event.plan_item_id:
                item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
                TrainingPlanItem.refresh_many([item], persist=True)
                _sync_plan_item_needs(item.pk)
        audit(actor=request.user, action='EventUndo', module='training',
              entity='TrainingEvent', entity_id=event.pk,
              details=f'{event.code}: {previous} -> {target}', request=request,
              severity='warning')
        messages.success(request, f'تم {rule["label"]}.')
        return redirect('training:event_detail', pk=event.pk)

    def _undo_side_effects(self, event, status, target):
        """عكس الآثار الجانبية للانتقال قبل التراجع؛ يعيد رسالة منع إن تعذّر."""
        if status == Statuses.OPEN_NOMINATION and target == Statuses.APPROVED:
            if event.nominations.exclude(status__in=['Cancelled', 'Apology']).exists():
                return 'ألغِ الترشيحات النشطة أولًا قبل التراجع عن فتح الترشيحات.'
            event.nomination_requests.update(
                status=Statuses.CANCELLED, close_reason='تراجع عن فتح الترشيحات')
        elif status == Statuses.CLOSED_NOMINATION and target == Statuses.OPEN_NOMINATION:
            sync_group_nomination_requests(event, reopen=True)
        elif status == Statuses.IN_PROGRESS:
            if target == Statuses.CLOSED_NOMINATION:
                blocker = event_execution_error(event)
                if blocker:
                    return blocker
                event.groups.filter(status=Statuses.IN_PROGRESS).update(status=Statuses.PLANNED)
            elif target == Statuses.CLOSED:
                if event.results.filter(approved=False).exclude(group__status=Statuses.CANCELLED).exists():
                    return 'اعتمد النتائج المعدلة قبل إعادة الإغلاق.'
                event.groups.filter(status=Statuses.IN_PROGRESS).update(status=Statuses.COMPLETED)
        elif status == Statuses.COMPLETED and target in {Statuses.PENDING_RESULTS, Statuses.IN_PROGRESS}:
            if event.certificates.filter(revoked=False).exists():
                return 'ألغِ الشهادات السارية أولًا قبل التراجع عن اعتماد النتائج.'
            logs = SapTransferLog.objects.select_for_update().filter(
                source='Result', result__event=event, result__approved=True)
            if 'Sent' in list(logs.values_list('status', flat=True)):
                return 'سبق ترحيل النتائج إلى SAP. يلزم تصحيح الترحيل قبل سحب الاعتماد.'
            logs.filter(status__in=['Pending', 'Failed']).update(
                status='Skipped', error='سُحب اعتماد النتائج')
            event.results.filter(approved=True).update(
                approved=False, approved_by='', approved_at=None)
            event.groups.filter(status=Statuses.COMPLETED).update(status=Statuses.IN_PROGRESS)
        return ''

    def _transition(self, request, event, action):
        if not can_transition(event, action, request.user):
            messages.error(request, 'الإجراء غير متاح في الحالة الحالية أو لا تملك صلاحيته.')
            return redirect('training:event_detail', pk=event.pk)
        reason = request.POST.get('reason', '').strip()
        if action in {'cancel', 'return', 'return-results', 'reopen'} and not reason:
            messages.error(request, 'السبب مطلوب لتنفيذ هذا الإجراء.')
            return redirect('training:event_detail', pk=event.pk)

        with transaction.atomic():
            event = TrainingEvent.objects.select_for_update().get(pk=event.pk)
            if not can_transition(event, action, request.user):
                messages.error(request, 'الإجراء غير متاح في الحالة الحالية أو لا تملك صلاحيته.')
                return redirect('training:event_detail', pk=event.pk)
            previous = event.status
            if action in {'submit', 'approve', 'start'} and any(row['state'] == 'bad' for row in readiness(event)):
                messages.error(request, 'استكمل متطلبات الجاهزية في ملخص الحدث قبل المتابعة.')
                return redirect('training:event_detail', pk=event.pk)
            if action in {'submit', 'approve', 'open-nominations', 'start'} and event.plan_item_id:
                error = event.plan_item.validate_event_allocation(
                    event.target_count, event.start_date, event.end_date, event.delivery_type,
                    event.program, existing=event, allow_duplicate=True)
                if error:
                    messages.error(request, error)
                    return redirect('training:event_detail', pk=event.pk)
            if action in {'submit-results', 'approve-results'}:
                error = event_results_error(event)
                if error:
                    messages.error(request, error)
                    return redirect('training:event_detail', pk=event.pk)
            previous_notifications = list(Notification.objects.filter(
                subject_type='TrainingEvent', subject_id=str(event.pk),
                category__in=['Action', 'Queue', 'Escalation'], completed_at__isnull=True,
            ).values_list('pk', flat=True))
            if action == 'submit' and uses_plan_approval(event):
                event.status = Statuses.APPROVED
                reason = 'اكتملت الجاهزية وفق بند الخطة المعتمدة'
            elif action == 'submit':
                event.status = Statuses.PENDING_APPROVAL
                notify_role('ApprovalOfficer', f'حدث بانتظار الاعتماد: {event.name}',
                            f'{event.code} · {event.program.name}',
                            reverse('training:event_detail', args=[event.pk]), category='Action',
                            module='training', subject_type='TrainingEvent', subject_id=event.pk,
                            required_action='اعتماد الحدث')
            elif action == 'approve':
                event.status = Statuses.APPROVED
                notify_role('TrainingPlanner', f'تم اعتماد الحدث: {event.name}',
                            f'{event.code} · يمكن فتح الترشيحات',
                            reverse('training:event_detail', args=[event.pk]), category='Info',
                            module='training', subject_type='TrainingEvent', subject_id=event.pk)
            elif action == 'return':
                event.status = Statuses.RETURNED
                notify_role('EventOfficer', f'إرجاع حدث للتعديل: {event.name}',
                            f'{event.code} · {reason}',
                            reverse('training:event_detail', args=[event.pk]), category='Action',
                            module='training', subject_type='TrainingEvent', subject_id=event.pk,
                            required_action='تعديل الحدث وإعادة إرساله للاعتماد')
            elif action == 'open-nominations':
                event.status = Statuses.OPEN_NOMINATION
                self._create_nomination_requests(event, request.user)
            elif action == 'close-nominations':
                event.status = Statuses.CLOSED_NOMINATION
                event.nomination_requests.filter(status=Statuses.OPEN).update(
                    status=Statuses.CLOSED, closed_at=timezone.now(), closed_by=request.user.username,
                    close_reason='إغلاق الترشيحات مع بدء التنفيذ')
            elif action == 'start':
                event.status = Statuses.IN_PROGRESS
                event.groups.exclude(status=Statuses.CANCELLED).update(status=Statuses.IN_PROGRESS)
            elif action == 'submit-results':
                event.status = Statuses.PENDING_RESULTS
                notify_role('ApprovalOfficer', f'نتائج بانتظار الاعتماد: {event.name}',
                            event.code, reverse('training:event_detail', args=[event.pk]) + '?tab=results',
                            category='Action', module='training', subject_type='TrainingEvent',
                            subject_id=event.pk, required_action='مراجعة النتائج واعتمادها')
            elif action == 'approve-results':
                event.status = Statuses.COMPLETED
                approve_event_results(event, request.user, record_state=False)
            elif action == 'return-results':
                event.status = Statuses.IN_PROGRESS
                notify_role('EventOfficer', f'إرجاع نتائج للتعديل: {event.name}',
                            f'{event.code} · {reason}',
                            reverse('training:event_detail', args=[event.pk]) + '?tab=results',
                            category='Action', module='training', subject_type='TrainingEvent',
                            subject_id=event.pk, required_action='تصحيح النتائج وإعادة إرسالها')
            elif action == 'close':
                unfinished = event.groups.exclude(
                    status__in=[Statuses.COMPLETED, Statuses.CANCELLED]).count()
                unapproved = active_results(event.results.filter(approved=False)).count()
                if unfinished or unapproved:
                    messages.error(
                        request,
                        f'لا يمكن إغلاق الحدث: {unfinished} مجموعة لم تكتمل '
                        f'و{unapproved} نتيجة غير معتمدة.')
                    return redirect('training:event_detail', pk=event.pk)
                event.status = Statuses.CLOSED
                if not reason:
                    reason = _close_summary(event)
            elif action == 'reopen':
                blocker = self._undo_side_effects(event, Statuses.COMPLETED, Statuses.IN_PROGRESS)
                if blocker:
                    messages.error(request, blocker)
                    return redirect('training:event_detail', pk=event.pk)
                event.status = Statuses.IN_PROGRESS
                event.groups.exclude(status=Statuses.CANCELLED).update(status=Statuses.IN_PROGRESS)
                notify_role('EventOfficer', f'إعادة فتح حدث مغلق: {event.name}',
                            f'{event.code} · السبب: {reason}',
                            reverse('training:event_detail', args=[event.pk]),
                            category='Action', module='training', subject_type='TrainingEvent',
                            subject_id=event.pk, required_action='مراجعة بيانات الحدث')
            elif action == 'cancel':
                blocker = event_execution_error(event)
                if blocker:
                    messages.error(request, blocker)
                    return redirect('training:event_detail', pk=event.pk)
                event.status = Statuses.CANCELLED
                event.nomination_requests.filter(status__in=[Statuses.OPEN, 'Completed']).update(
                    status=Statuses.CANCELLED, close_reason=reason)
                event.groups.exclude(status=Statuses.CANCELLED).update(
                    status=Statuses.CANCELLED)
                for nomination in event.nominations.filter(
                    status__in=['Pending', 'Confirmed', 'Waitlist'],
                ).select_related('group'):
                    _update_nomination_status(
                        nomination, 'Cancelled', actor=request.user, event=event)
            event.save(update_fields=['status'])
            Notification.objects.filter(pk__in=previous_notifications).update(completed_at=timezone.now())
            if action in {'close-nominations', 'cancel'}:
                for request_id in event.nomination_requests.values_list('pk', flat=True):
                    complete_notifications('NominationRequest', request_id)
            _record_event_state(event, request.user.username,
                                from_status=previous, reason=reason)
            if event.plan_item_id:
                item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
                TrainingPlanItem.refresh_many([item], persist=True)
                _sync_plan_item_needs(item.pk)
        audit(actor=request.user, action=f'Event{action.title().replace("-", "")}', module='training',
              entity='TrainingEvent', entity_id=event.pk, details=f'{event.code}: {previous} -> {event.status}',
              request=request, severity='warning' if action == 'cancel' else 'info')
        messages.success(request, 'تم تنفيذ الإجراء على الحدث.')
        return redirect('training:event_detail', pk=event.pk)

    def _create_nomination_requests(self, event, actor):
        sync_group_nomination_requests(event)

    @transaction.atomic
    def _add_item(self, request, event, action):
        item_type = action.removeprefix('add-')
        spec = EVENT_ITEM_TYPES.get(item_type)
        if spec is None or not request.user.has_any(*spec['capabilities']):
            raise PermissionDenied('لا تملك صلاحية تعديل بيانات هذا الحدث.')
        if spec['model'] is EventTargetUnit:
            messages.error(request, 'الوحدات وحصصها تُشتق من المجموعات؛ عدّل توزيع المجموعة.')
            return redirect('training:event_detail', pk=event.pk)
        event = _lock_group_context(event)
        blocker = event_item_mutation_error(event)
        if blocker:
            messages.error(request, blocker)
            return redirect('training:event_detail', pk=event.pk)
        form = scoped_item_form(event, spec, data=request.POST, files=request.FILES)
        if spec['model'] is EventDay:
            session_rows, session_errors = _day_session_rows(request.POST)
            try:
                day_date = parse_date(form.data.get('date') or '')
            except (ValueError, TypeError):
                day_date = None
            if session_rows:
                session_errors = session_errors + _day_session_errors(session_rows, day_date)
        else:
            session_rows, session_errors = [], []
        if not form.is_valid() or session_errors:
            messages.error(request, 'تعذر الحفظ: ' + ' '.join(
                [str(error) for errors in form.errors.values() for error in errors] + session_errors))
            requested_tab = request.POST.get('tab', spec['tab'])
            if requested_tab not in EVENT_TABS:
                requested_tab = spec['tab']
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab={requested_tab}")
        try:
            with transaction.atomic():
                instance = form.save(commit=False)
                attach_item_defaults(instance, event)
                instance.save()
                form.save_m2m()
                if session_rows:
                    _create_day_sessions(instance, session_rows)
                if spec['model'] is EventGroup:
                    _save_group_units(form, instance)
                    _sync_plan_item_needs(event.plan_item_id)
                hours_group = _hours_group_for(instance)
                if hours_group is not None:
                    recalc_group_hours(hours_group)
                if spec['model'] is EventCost and event.plan_item_id:
                    item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
                    TrainingPlanItem.refresh_many([item], persist=True)
                audit(actor=request.user, action='Create', module='training', entity=spec['model'].__name__,
                      entity_id=instance.pk, details=str(instance), request=request)
        except (IntegrityError, ProtectedError):
            messages.error(request, 'تعذر الحفظ لتعارض في البيانات المرتبطة. راجع القيم المدخلة وحاول مجددًا.')
            requested_tab = request.POST.get('tab', spec['tab'])
            if requested_tab not in EVENT_TABS:
                requested_tab = spec['tab']
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab={requested_tab}")
        messages.success(request, 'تم حفظ البيانات.')
        return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab={spec['tab']}")


class EventItemViewMixin(CapabilityRequiredMixin):
    def has_required_capability(self, user):
        return user.has_any(*event_item_spec(self.kwargs['item_type'])['capabilities'])

    def get_event(self):
        event = get_object_or_404(TrainingEvent, pk=self.kwargs['pk'])
        if not event_in_scope(self.request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        return event

    def get_item(self, event, spec):
        queryset = spec['model'].objects.all()
        if spec['select_related']:
            queryset = queryset.select_related(*spec['select_related'])
        instance = get_object_or_404(queryset, pk=self.kwargs['item_pk'])
        if event_item_event_id(instance) != event.pk:
            raise Http404('العنصر لا يتبع هذا الحدث.')
        return instance

    def item_url(self, event, spec):
        return f"{reverse('training:event_detail', args=[event.pk])}?tab={spec['tab']}"

    def form_page(self, event, spec, form, *, status=200, item=None):
        modal = self.request.GET.get('modal') == '1'
        context = {
            'form': form,
            'event': event,
            'page_title': f'تعديل {spec["label"]}',
            'page_subtitle': f'{event.code} · {item if item is not None else event.name}',
            'page_icon': 'edit',
            'back_url': self.item_url(event, spec),
            'modal': modal,
            'modal_next': '',
            'locked_names': [],
        }
        if spec['model'] is EventDay:
            context.update(
                day_editor=item,
                trainers=Trainer.objects.filter(status=Statuses.ACCREDITED),
                materials=ScientificMaterial.objects.filter(is_active=True),
            )
        template = ('training/partials/resource_form_fragment.html' if modal
                    else 'training/model_form.html')
        return render(self.request, template, context, status=status)


class EventItemUpdateView(EventItemViewMixin, View):
    def get(self, request, *args, **kwargs):
        event = self.get_event()
        spec = event_item_spec(kwargs['item_type'])
        instance = self.get_item(event, spec)
        blocker = event_item_mutation_error(event, instance)
        if blocker:
            messages.error(request, blocker)
            return redirect(self.item_url(event, spec))
        if spec['model'] is EventGroup and instance.status != Statuses.PLANNED:
            messages.error(request, 'لا يمكن تعديل مجموعة بدأت إجراءاتها الفعلية.')
            return redirect(self.item_url(event, spec))
        return self.form_page(event, spec, scoped_item_form(event, spec, instance=instance),
                              item=instance)

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        event = self.get_event()
        spec = event_item_spec(kwargs['item_type'])
        event = _lock_group_context(event)
        instance = self.get_item(event, spec)
        blocker = event_item_mutation_error(event, instance)
        if blocker:
            messages.error(request, blocker)
            return redirect(self.item_url(event, spec))
        if spec['model'] is EventGroup and instance.status != Statuses.PLANNED:
            messages.error(request, 'لا يمكن تعديل مجموعة بدأت إجراءاتها الفعلية.')
            return redirect(self.item_url(event, spec))
        form = scoped_item_form(event, spec, data=request.POST, files=request.FILES, instance=instance)
        if spec['model'] is EventDay:
            session_rows, session_errors = _day_session_rows(request.POST)
        else:
            session_rows, session_errors = [], []
        if not form.is_valid():
            for error in session_errors:
                form.add_error(None, error)
            return self.form_page(event, spec, form, status=400, item=instance)
        if session_rows:
            session_errors = session_errors + _day_session_errors(
                session_rows, form.cleaned_data.get('date') or instance.date)
        if session_errors:
            for error in session_errors:
                form.add_error(None, error)
            return self.form_page(event, spec, form, status=400, item=instance)
        try:
            with transaction.atomic():
                instance = form.save(commit=False)
                attach_item_defaults(instance, event)
                instance.save()
                form.save_m2m()
                if session_rows:
                    _create_day_sessions(instance, session_rows)
                if spec['model'] is EventGroup:
                    _save_group_units(form, instance)
                    _sync_plan_item_needs(event.plan_item_id)
                hours_group = _hours_group_for(instance)
                if hours_group is not None:
                    recalc_group_hours(hours_group)
                if spec['model'] is EventCost and event.plan_item_id:
                    item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
                    TrainingPlanItem.refresh_many([item], persist=True)
                audit(actor=request.user, action='Update', module='training', entity=spec['model'].__name__,
                      entity_id=instance.pk, details=str(instance), request=request)
        except (IntegrityError, ProtectedError):
            form.add_error(None, 'تعذر الحفظ لتعارض في البيانات المرتبطة. راجع القيم المدخلة وحاول مجددًا.')
            return self.form_page(event, spec, form, status=400, item=instance)
        messages.success(request, f'تم تحديث {spec["label"]}.')
        if request.GET.get('modal') == '1':
            return JsonResponse({'ok': True, 'redirect': self.item_url(event, spec)})
        return redirect(self.item_url(event, spec))


class EventItemDeleteView(EventItemViewMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        event = _lock_group_context(self.get_event())
        spec = event_item_spec(kwargs['item_type'])
        instance = self.get_item(event, spec)
        blocker = event_item_mutation_error(event, instance, deleting=True)
        if blocker:
            messages.error(request, blocker)
            return redirect(self.item_url(event, spec))
        label = str(instance)
        hours_group = _hours_group_for(instance)
        try:
            with transaction.atomic():
                instance.delete()
                if hours_group is not None:
                    recalc_group_hours(hours_group)
                if spec['model'] is EventGroup:
                    sync_group_nomination_requests(event)
                    _sync_plan_item_needs(event.plan_item_id)
                if spec['model'] is EventCost and event.plan_item_id:
                    item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
                    TrainingPlanItem.refresh_many([item], persist=True)
                audit(actor=request.user, action='Delete', module='training', entity=spec['model'].__name__,
                      entity_id=kwargs['item_pk'], details=label, request=request, severity='warning')
        except (ProtectedError, IntegrityError):
            messages.error(request, f'لا يمكن حذف {spec["label"]} لوجود بيانات مرتبطة به. '
                                    'أزل الارتباطات أولًا ثم أعد المحاولة.')
            return redirect(self.item_url(event, spec))
        messages.success(request, f'تم حذف {spec["label"]}.')
        return redirect(self.item_url(event, spec))


def _posted_datetime(value):
    if not value:
        return None
    try:
        parsed = parse_datetime(value)
    except (ValueError, TypeError):
        return None
    if parsed and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


class EventEvaluationLinkView(CapabilityRequiredMixin, View):
    any_capabilities = (Caps.TRAINING_EVENTS, Caps.TRAINING_MASTERS)

    def get_event(self):
        event = get_object_or_404(TrainingEvent, pk=self.kwargs['pk'])
        if not event_in_scope(self.request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        return event

    def back(self, event):
        return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=evaluations")

    def post(self, request, pk):
        event = self.get_event()
        template = get_object_or_404(EvaluationTemplate, pk=request.POST.get('template') or 0)
        if template.status != Statuses.APPROVED or template.archived:
            messages.error(request, 'لا يمكن ربط استبيان تقييم غير معتمد أو مؤرشف. اعتمد الاستبيان أولًا.')
            return self.back(event)
        if event.status in {Statuses.COMPLETED, Statuses.CLOSED, Statuses.CANCELLED}:
            messages.error(request, 'لا يمكن ربط استبيان تقييم بعد اكتمال الحدث أو إغلاقه أو إلغائه.')
            return self.back(event)
        audience = request.POST.get('audience', 'Trainee')
        if audience not in {'Trainee', 'Manager'}:
            audience = 'Trainee'
        raw_opens = (request.POST.get('opens_at') or '').strip()
        raw_closes = (request.POST.get('closes_at') or '').strip()
        opens_at = _posted_datetime(raw_opens)
        closes_at = _posted_datetime(raw_closes)
        if (raw_opens and opens_at is None) or (raw_closes and closes_at is None):
            messages.error(request, 'تاريخ ووقت الفتح أو الإغلاق غير صحيح.')
            return self.back(event)
        if opens_at and closes_at and closes_at <= opens_at:
            messages.error(request, 'تاريخ الإغلاق يجب أن يكون بعد تاريخ الفتح.')
            return self.back(event)
        version = pin_template_version(template, request.user)
        link, created = EventEvaluationLink.objects.get_or_create(
            event=event, template=template, audience=audience,
            defaults={'opens_at': opens_at, 'closes_at': closes_at,
                      'active': request.POST.get('active') == 'on',
                      'template_version': version},
        )
        if not created:
            link.opens_at = opens_at
            link.closes_at = closes_at
            link.active = request.POST.get('active') == 'on'
            link.template_version = version
            link.save(update_fields=['opens_at', 'closes_at', 'active', 'template_version'])
            audit(actor=request.user, action='Update', module='training',
                  entity='EventEvaluationLink', entity_id=link.pk,
                  details=f'{event.code} · {template.name} · {audience}', request=request)
            messages.success(request, 'تم تحديث استبيان التقييم المرتبط.')
            return self.back(event)
        audit(actor=request.user, action='Create', module='training', entity='EventEvaluationLink',
              entity_id=link.pk, details=f'{event.code} · {template.name} · {audience}', request=request)
        messages.success(request, 'تم ربط استبيان التقييم بالحدث.')
        return self.back(event)


class EventEvaluationLinkDeleteView(CapabilityRequiredMixin, View):
    any_capabilities = (Caps.TRAINING_EVENTS, Caps.TRAINING_MASTERS)

    def post(self, request, pk, link_pk):
        event = get_object_or_404(TrainingEvent, pk=pk)
        if not event_in_scope(request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        link = get_object_or_404(EventEvaluationLink, pk=link_pk, event=event)
        if link.paper_forms.exists() or EvaluationResponse.objects.filter(
                event=event, template=link.template, audience=link.audience).exists():
            link.active = False
            link.save(update_fields=['active'])
            audit(actor=request.user, action='Deactivate', module='training', entity='EventEvaluationLink',
                  entity_id=link.pk, details='إيقاف الإتاحة مع الاحتفاظ بالاستمارات والردود', request=request)
            messages.success(request, 'تم إيقاف إتاحة الاستبيان مع الاحتفاظ بالاستمارات والردود السابقة.')
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=evaluations")
        label = f'{event.code} · {link.template.name} · {link.audience}'
        link.delete()
        audit(actor=request.user, action='Delete', module='training', entity='EventEvaluationLink',
              entity_id=link_pk, details=label, request=request, severity='warning')
        messages.success(request, 'تم إلغاء ربط استبيان التقييم.')
        return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=evaluations")


def _close_summary(event):
    """ملخص الإغلاق النهائي للحدث — يُسجل في سجل الحالة كسبب الإغلاق."""
    groups = event.groups.count()
    confirmed = event.nominations.filter(status='Confirmed').count()
    results = active_results(event.results.filter(approved=True))
    passed = results.filter(status='Passed').count()
    failed = results.filter(status='Failed').count()
    absent = results.filter(status='Absent').count()
    certificates = event.certificates.filter(revoked=False).exclude(
        group__status=Statuses.CANCELLED).count()
    sap = SapTransferLog.objects.filter(source='Result', result__in=results)
    sent = sap.filter(status='Sent').count()
    failed_sap = sap.filter(status='Failed').count()
    return (f'إغلاق نهائي: {groups} مجموعة · {confirmed} مرشح مؤكد · {passed} ناجح · '
            f'{failed} راسب · {absent} متغيب · {certificates} شهادة · '
            f'ترحيل SAP {sent} ناجح/{failed_sap} فاشل')


class TrainingEventPdfView(CapabilityRequiredMixin, View):
    capability = Caps.TRAINING_VIEW

    def get(self, request, pk):
        event = get_object_or_404(
            TrainingEvent.objects.select_related('program').prefetch_related(
                'groups__days__sessions__trainer',
                'groups__trainers__trainer',
                'groups__coordinators__coordinator',
                'groups__equipment__equipment_type',
                'groups__materials__material',
                'groups__materials__material_version',
                'groups__unit_allocations__target_unit',
                'groups__nominations',
                'target_units',
                'costs',
                'nominations__group',
                'evaluation_links__template',
                'history',
            ),
            pk=pk,
        )
        if not event_in_scope(request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        audit(actor=request.user, action='EventPrinted', module='training', entity='TrainingEvent',
              entity_id=event.pk, details=event.code, request=request)

        groups = list(
            event.groups.select_related('hall', 'external_entity')
            .annotate(confirmed_total=Count(
                'nominations', filter=Q(nominations__status='Confirmed')))
        )
        nomination_counts = event.nominations.aggregate(
            total=Count('id'),
            confirmed=Count('id', filter=Q(status='Confirmed')),
            pending=Count('id', filter=Q(status='Pending')),
            apology=Count('id', filter=Q(status='Apology')),
            cancelled=Count('id', filter=Q(status='Cancelled')),
        )
        results = active_results(event.results).select_related('group')
        result_stats = results.aggregate(
            total=Count('id'),
            passed=Count('id', filter=Q(status='Passed')),
            failed=Count('id', filter=Q(status='Failed')),
            absent=Count('id', filter=Q(status='Absent')),
            attendance_avg=Avg('attendance_percent'),
            score_avg=Avg('final_score'),
        )
        tests = AssessmentTest.objects.filter(group__event=event).select_related('group')

        sections = [
            {'heading': 'المجموعات', 'table': {
                'headers': ['المجموعة', 'من', 'إلى', 'السعة', 'الموقع', 'الحالة', 'المؤكد/السعة'],
                'rows': [[group.name,
                          _export_date(group.start_date),
                          _export_date(group.end_date),
                          group.capacity,
                          (group.hall.name if group.hall else (group.external_entity.name if group.external_entity else '—')),
                          group.get_status_display(),
                          f'{group.confirmed_total}/{group.capacity}'] for group in groups],
            }},
            {'heading': 'الجدول الزمني والجلسات', 'table': {
                'headers': ['المجموعة', 'التاريخ', 'الجلسة', 'من', 'إلى', 'المدرب', 'ساعات'],
                'rows': [[group.name,
                          _export_date(day.date),
                          session.title,
                          _export_time(session.start_time),
                          _export_time(session.end_time),
                          session.trainer.full_name if session.trainer else '—',
                          session.hours]
                         for group in groups
                         for day in group.days.all()
                         for session in day.sessions.all()] or [['—', '—', 'لا توجد جلسات مجدولة', '—', '—', '—', '—']],
            }},
            {'heading': 'فريق العمل', 'table': {
                'headers': ['المجموعة', 'النوع', 'الاسم', 'التصنيف', 'الساعات', 'الأيام'],
                'rows': [[group.name, 'مدرب',
                          item.trainer_name or (item.trainer.full_name if item.trainer else '—'),
                          item.trainer.get_trainer_type_display() if item.trainer
                          else item.get_assignment_type_display(),
                          item.calculated_hours, item.calculated_days]
                         for group in groups for item in group.trainers.all()] +
                        [[group.name, 'منسق',
                          item.name or (item.coordinator.full_name if item.coordinator else '—'),
                          item.get_role_display(), item.calculated_hours, item.calculated_days]
                         for group in groups for item in group.coordinators.all()] or [['—', '—', 'لا يوجد فريق معين', '—', '—', '—']],
            }},
            {'heading': 'التجهيزات والمواد', 'table': {
                'headers': ['المجموعة', 'النوع', 'الاسم', 'المطلوب', 'المتاح', 'العجز/الإصدار'],
                'rows': [[group.name, 'تجهيز', item.equipment_type.name,
                          item.required_qty, item.available_qty, item.shortage_qty]
                         for group in groups for item in group.equipment.all()] +
                        [[group.name, 'مادة علمية', item.material.name,
                          item.material_version.version_no if item.material_version else '—',
                          item.access_level or '—', '—']
                         for group in groups for item in group.materials.all()] or [['—', '—', 'لا توجد تجهيزات أو مواد', '—', '—', '—']],
            }},
            {'heading': 'الوحدات المستهدفة', 'table': {
                'headers': ['الوحدة', 'العدد المطلوب', 'آخر موعد'],
                'rows': [[unit.org_unit_name, unit.required_count, _export_date(unit.last_nomination_date)]
                         for unit in event.target_units.all()] or [['—', '—', '—']],
            }},
            {'heading': 'التوزيع على المجموعات', 'table': {
                'headers': ['المجموعة', 'الوحدة', 'العدد المخصص'],
                'rows': [[allocation.group.name, allocation.target_unit.org_unit_name, allocation.allocated_count]
                         for group in groups for allocation in group.unit_allocations.all()] or [['—', '—', '—']],
            }},
            {'heading': 'الترشيحات', 'table': {
                'headers': ['الإجمالي', 'مؤكد', 'قيد الانتظار', 'معتذر', 'ملغي'],
                'rows': [[nomination_counts['total'], nomination_counts['confirmed'],
                          nomination_counts['pending'], nomination_counts['apology'],
                          nomination_counts['cancelled']]],
            }},
            {'heading': 'النتائج', 'table': {
                'headers': ['الإجمالي', 'ناجح', 'راسب', 'غائب', 'معدل الحضور', 'معدل الدرجات'],
                'rows': [[result_stats['total'], result_stats['passed'],
                          result_stats['failed'], result_stats['absent'],
                          f'{result_stats["attendance_avg"] or 0:.1f}%',
                          f'{result_stats["score_avg"] or 0:.2f}']] if result_stats['total']
                          else [['لا توجد نتائج محسوبة بعد']],
            }},
            {'heading': 'الاختبارات', 'table': {
                'headers': ['الاختبار', 'المجموعة', 'النوع', 'التاريخ', 'العظمى', 'النجاح', 'الوزن'],
                'rows': [[test.name, test.group.name, test.get_test_type_display(),
                          _export_date(test.test_date), test.max_score, test.pass_score, test.weight]
                         for test in tests] or [['—', '—', 'لا توجد اختبارات', '—', '—', '—', '—']],
            }},
            {'heading': 'التكاليف', 'table': {
                'headers': ['البند', 'المجموعة', 'الكمية', 'تكلفة الوحدة', 'الإجمالي التقديري', 'الفعلي', 'العملة'],
                'rows': [[cost.get_cost_item_display(),
                          cost.group.name if cost.group else 'الحدث',
                          cost.quantity, cost.unit_cost, cost.estimated_total,
                          cost.actual_cost, cost.currency]
                         for cost in event.costs.all()] or [['—', '—', 'لا توجد بنود تكلفة', '—', '—', '—', '—']],
            }},
        ]
        if event.evaluation_links.exists():
            sections.append({
                'heading': 'استبيانات التقييم', 'table': {
                'headers': ['الاستبيان', 'النوع', 'الجمهور', 'يفتح', 'يغلق', 'نشط'],
                'rows': [[link.template.name, link.template.get_type_display(),
                          EVALUATION_AUDIENCE_LABELS.get(link.audience, link.audience),
                          _export_datetime(link.opens_at),
                          _export_datetime(link.closes_at),
                          'نعم' if link.active else 'لا']
                         for link in event.evaluation_links.all()],
            }})

        return pdf_response(
            filename=f'حدث-{event.code}.pdf',
            title=f'حدث تدريبي: {event.name}',
            subtitle=f'{event.code} · {event.program.name} · {event.get_status_display()}',
            meta=[
                ('نوع التدريب', event.get_delivery_type_display()),
                ('الفترة', f'{_export_date(event.start_date)} — {_export_date(event.end_date)}'),
                ('العدد المستهدف', str(event.target_count)),
                ('السعة الإجمالية', str(event.total_capacity)),
                ('مسئول الحدث', event.owner_name or '—'),
                ('الحالة', event.get_status_display()),
            ],
            sections=sections,
            generated_by=user_display_name(request.user),
        )
