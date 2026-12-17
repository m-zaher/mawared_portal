import json
from collections import defaultdict
from datetime import date
from functools import lru_cache
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.text import Truncator
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.models import OrgUnit, User
from accounts.permissions import CapabilityRequiredMixin, Caps
from core.services import audit, complete_notifications, notify, safe_redirect_target
from core.table import Column, TableMixin

from ..access import (
    can_enter_need_unit,
    need_in_scope,
    survey_unit_scope_q,
    training_need_scope_q,
)
from ..forms import CategoryOptionSelect, build_model_form, selected_category_id
from ..models import (
    PRIORITY_CHOICES,
    NameOf,
    NeedsSurveyCycle,
    NeedsSurveyDelegation,
    NeedsSurveyRequest,
    NeedsSurveyUnit,
    PlanItemNeed,
    Statuses,
    TrainingCategory,
    TrainingNeed,
    TrainingPlan,
    TrainingPlanItem,
    TrainingProgram,
)
from .masters import ModalFormMixin

NEED_EDITABLE_STATUSES = {
    Statuses.DRAFT, Statuses.NEED_SENT, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY,
}
REQUEST_EDITABLE_STATUSES = {'Pending', 'Returned', 'Approved'}
REQUEST_UNFINISHED_STATUSES = {'Pending', 'Returned', 'Submitted'}
NEED_BLOCKED_STATUSES = {Statuses.DRAFT, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY}
NEED_REVIEW_ACTIONS = {
    'approve': ({Statuses.NEED_PENDING_REVIEW}, Statuses.APPROVED),
    'return': ({Statuses.NEED_PENDING_REVIEW, Statuses.APPROVED}, Statuses.NEED_RETURNED),
    'exclude': ({Statuses.NEED_PENDING_REVIEW, Statuses.APPROVED, Statuses.NEED_RETURNED,
                 Statuses.NEED_INQUIRY}, Statuses.NEED_EXCLUDED),
    'inquire': ({Statuses.NEED_PENDING_REVIEW}, Statuses.NEED_INQUIRY),
    'undo-review': ({Statuses.APPROVED, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY,
                     Statuses.NEED_EXCLUDED}, Statuses.NEED_PENDING_REVIEW),
}
REVIEWED_NEED_STATUSES = {
    Statuses.APPROVED, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY,
    Statuses.NEED_EXCLUDED, Statuses.NEED_CONVERTED,
    Statuses.NEED_PLANNED_EXECUTION, Statuses.NEED_EXECUTED,
}
REVIEW_TAB_FILTERS = {
    'pending': Q(status=Statuses.NEED_PENDING_REVIEW),
    'reviewed': Q(status__in=REVIEWED_NEED_STATUSES),
    'all': Q(),
}


def need_data_missing(need):
    return not need.category_id or not need.proposed_program_id


def _need_detail_url(need, return_to=''):
    url = reverse('training:need_detail', args=[need.pk])
    return f'{url}?{urlencode({"from": return_to})}' if return_to else url


def _need_source_breadcrumbs(return_to, cycle=None):
    surveys_url = reverse('training:needs_surveys')
    tasks_url = reverse('training:my_needs_tasks')
    review_url = reverse('training:needs')
    plans_url = reverse('training:plans')
    if cycle is not None:
        survey_url = reverse('training:survey_detail', args=[cycle.pk])
        survey_needs_url = reverse('training:survey_needs_table', args=[cycle.pk])
        if return_to.startswith(survey_needs_url):
            return [
                {'label': 'عمليات حصر الاحتياجات', 'url': surveys_url},
                {'label': cycle.name, 'url': survey_url},
                {'label': 'الاحتياجات المسجلة', 'url': return_to},
            ]
        if return_to.startswith(survey_url):
            return [
                {'label': 'عمليات حصر الاحتياجات', 'url': surveys_url},
                {'label': cycle.name, 'url': survey_url},
            ]
    if return_to.startswith(tasks_url):
        return [
            {'label': 'عمليات حصر الاحتياجات', 'url': surveys_url},
            {'label': 'مهام حصر الاحتياجات', 'url': return_to},
        ]
    if return_to.startswith(review_url):
        return [{'label': 'مراجعة الاحتياجات التدريبية', 'url': return_to}]
    if return_to.startswith(plans_url):
        chain = [{'label': 'الخطط التدريبية', 'url': plans_url}]
        if return_to != plans_url and not return_to.startswith(plans_url + '?'):
            chain.append({'label': 'الخطة التدريبية', 'url': return_to})
        return chain
    if return_to.startswith(surveys_url):
        return [
            {'label': 'عمليات حصر الاحتياجات', 'url': surveys_url},
            {'label': 'عملية الحصر', 'url': return_to},
        ]
    return [
        {'label': 'عمليات حصر الاحتياجات', 'url': surveys_url},
        {'label': 'مهام حصر الاحتياجات', 'url': tasks_url},
    ]


def cycle_accepts_needs(cycle):
    today = timezone.localdate()
    return cycle.status == Statuses.OPEN and cycle.start_date <= today <= cycle.end_date


def need_action_allowed(need, action):
    allowed = NEED_REVIEW_ACTIONS.get(action)
    return bool(
        allowed
        and need.status in allowed[0]
        and not need.plan_links.exists()
    )


def need_unit_accepts_edits(need):
    return NeedsSurveyUnit.objects.filter(
        cycle_id=need.cycle_id, org_unit_code=need.org_unit_code, no_needs=False,
    ).filter(request__status__in=REQUEST_EDITABLE_STATUSES).exists()


def unit_accepts_assignment(unit):
    return (unit.cycle.status != Statuses.CLOSED
            and unit.request.status in REQUEST_EDITABLE_STATUSES
            and not unit.no_needs)


def survey_form_class():
    def extra_clean(form, data):
        start = data.get('start_date')
        end = data.get('end_date')
        if start and end and end < start:
            form.add_error('end_date', 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.')

    return build_model_form(
        NeedsSurveyCycle, ['name', 'target_year', 'start_date', 'end_date', 'instructions'],
        extra_clean=extra_clean,
    )


def _decode_unit_codes(raw):
    try:
        values = json.loads(raw or '[]')
    except (TypeError, ValueError):
        return []
    if not isinstance(values, list):
        return []
    return [str(code).strip() for code in values if str(code).strip()][:200]


def _parse_request_specs(request):
    """يقرأ طلبات الحصر من POST — req_<i> للطلب الجديد وreq_id_<i> لتعديل موجود."""
    specs = []
    index = 0
    while index < 50:
        units_raw = request.POST.get(f'req_units_{index}')
        approver = request.POST.get(f'req_approver_{index}', '').strip()
        title = request.POST.get(f'req_title_{index}', '').strip()
        rid = request.POST.get(f'req_id_{index}', '').strip()
        include_sub = request.POST.get(f'req_sub_{index}') == 'on'
        assignee_file = request.POST.get(f'req_assignee_{index}_file_number', '').strip()
        index += 1
        if units_raw is None and not approver and not title and not rid:
            continue
        codes = _decode_unit_codes(units_raw)
        spec = {
            'id': int(rid) if rid.isdigit() else None,
            'title': title[:160], 'codes': codes, 'approver': approver[:30],
            'include_sub_units': include_sub, 'assignee_file': assignee_file[:50],
        }
        manager_file = request.POST.get(f'req_approver_manager_{index - 1}_file_number')
        if manager_file is not None:
            spec['approver_manager_file'] = manager_file.strip()[:30]
            spec['approver_manager_name'] = request.POST.get(
                f'req_approver_manager_{index - 1}_name', '').strip()[:160]
        specs.append(spec)
    return specs


def _single_request_spec(request, req_id=None):
    return {
        'id': req_id,
        'title': request.POST.get('req_title', '').strip()[:160],
        'codes': _decode_unit_codes(request.POST.get('req_units')),
        'approver': request.POST.get('req_approver', '').strip()[:30],
        'include_sub_units': request.POST.get('req_sub') == 'on',
        'assignee_file': request.POST.get('req_assignee_file_number', '').strip()[:50],
        'approver_manager_file': request.POST.get(
            'req_approver_manager_file_number', '').strip()[:30],
        'approver_manager_name': request.POST.get('req_approver_manager_name', '').strip()[:160],
    }


def survey_unit_recipients(units, include_managers=False):
    units = list(units)
    if not units:
        return []
    unit_codes = {unit.org_unit_code for unit in units}
    assignees = {unit.assignee_username for unit in units if unit.assignee_username}
    delegates_by_unit = {}
    for row in NeedsSurveyDelegation.objects.filter(survey_unit__in=units).values_list(
            'survey_unit_id', 'username'):
        delegates_by_unit.setdefault(row[0], set()).add(row[1])
    responsible = assignees | {username for names in delegates_by_unit.values() for username in names}
    manager_files = {unit.manager_file_number for unit in units if unit.manager_file_number}
    users = User.objects.filter(is_active=True).prefetch_related('roles', 'org_unit').filter(
        Q(username__in=responsible)
        | (Q(org_unit__code__in=unit_codes)
           & (Q(employee_file_number__in=manager_files) | Q(roles__code='UnitManager')))
    ).distinct()
    by_username = {user.username: user for user in users if user.username in responsible}
    by_unit = {}
    for user in users:
        if user.org_unit_id and user.org_unit.code in unit_codes:
            by_unit.setdefault(user.org_unit.code, []).append(user)
    recipients = {}
    for unit in units:
        unit_users = [by_username[username] for username in delegates_by_unit.get(unit.pk, set())
                      if username in by_username]
        assignee = by_username.get(unit.assignee_username)
        if assignee:
            unit_users.append(assignee)
        if unit_users:
            for user in unit_users:
                recipients[user.pk] = user
            if not include_managers:
                continue
        for user in by_unit.get(unit.org_unit_code, []):
            if ((unit.manager_file_number
                 and user.employee_file_number == unit.manager_file_number)
                    or 'UnitManager' in user.role_codes):
                recipients[user.pk] = user
    return list(recipients.values())


def annotate_unit_needs(queryset):
    totals = (TrainingNeed.objects.filter(
        cycle_id=OuterRef('cycle_id'), org_unit_code=OuterRef('org_unit_code'))
        .order_by().values('cycle_id', 'org_unit_code')
        .annotate(total=Count('pk')).values('total'))
    blocked = (TrainingNeed.objects.filter(
        cycle_id=OuterRef('cycle_id'), org_unit_code=OuterRef('org_unit_code'),
        status__in=NEED_BLOCKED_STATUSES)
        .order_by().values('cycle_id', 'org_unit_code')
        .annotate(total=Count('pk')).values('total'))
    return queryset.annotate(
        needs_count=Coalesce(Subquery(totals, output_field=IntegerField()), 0),
        blocked_needs_count=Coalesce(Subquery(blocked, output_field=IntegerField()), 0),
    )


def _units_ready(units):
    return bool(units) and all(
        (unit.no_needs and unit.needs_count == 0)
        or (unit.needs_count > 0 and unit.blocked_needs_count == 0)
        for unit in units
    )


def request_is_ready(req):
    return _units_ready(list(annotate_unit_needs(req.units.all())))


def notify_unit_tasks(units, cycle, actor):
    missing = {}
    notified = 0
    for unit in units:
        recipients = survey_unit_recipients([unit])
        for target in recipients:
            notify(target, f'مهمة حصر احتياجات: {unit.org_unit_name}',
                   f'{cycle.name} · الطلب {unit.request.title or unit.request_id}. يرجى تسجيل احتياجات الوحدة.',
                   f"{reverse('training:my_needs_tasks')}?unit={unit.pk}",
                   category='Action', module='training', action_label='تسجيل الاحتياجات',
                   required_action='إدخال احتياجات الوحدة',
                   recipient_reason='مسؤول أو مدير الوحدة',
                   aggregate_key=f'survey-unit-task-{unit.pk}-{target.pk}',
                   subject_type='NeedsSurveyUnit', subject_id=unit.pk,
                   actor_username=actor.username)
        notified += len(recipients)
        if not recipients:
            missing.setdefault(unit.request_id, []).append(unit.org_unit_name)
    for request_id, names in missing.items():
        req = NeedsSurveyRequest.objects.filter(pk=request_id).first()
        if req is None:
            continue
        notify(actor, f'طلب حصر يحتاج تعيين مسؤول: {cycle.name}',
               f'الطلب «{req.title or req.pk}» يضم وحدات بلا مسؤول: {"، ".join(names[:3])}.',
               reverse('training:survey_detail', args=[cycle.pk]),
               category='Action', module='training', action_label='إسناد مسؤول',
               required_action='تعيين مسؤول لإدخال احتياجات الوحدات',
               recipient_reason='منشئ الطلب عند غياب مسؤول للوحدات',
               aggregate_key=f'survey-needs-assignee-{req.pk}-{actor.pk}',
               subject_type='NeedsSurveyRequest', subject_id=req.pk,
               actor_username=actor.username)
    return notified


def notify_need_manager(need, actor):
    """تنبيه رئيس الجهة المعتمدة بطلب الحصر — إشعار واحد مجمّع لكل طلب."""
    unit = NeedsSurveyUnit.objects.filter(
        cycle_id=need.cycle_id, org_unit_code=need.org_unit_code).select_related('request').first()
    if unit is None:
        return 0
    req = unit.request
    sent_count = TrainingNeed.objects.filter(
        cycle_id=need.cycle_id, status=Statuses.NEED_SENT,
        org_unit_code__in=req.units.values('org_unit_code')).count()
    notified = 0
    for manager in request_head_users(req):
        if manager == actor:
            continue
        notify(manager, f'تسجيل احتياجات جارٍ: {req.title or req.pk}',
               f'{need.cycle.name} · {sent_count} احتياج مُرسل من {req.units.count()} وحدة — '
               'يُرسل الطلب للاعتماد بعد اكتمال جميع الوحدات.',
               f"{reverse('training:survey_detail', args=[need.cycle_id])}?request={req.pk}",
               category='Info', module='training', action_label='عرض طلب الحصر',
               recipient_reason='رئيس الوحدة المعتمدة',
               aggregate_key=f'NeedManagerReview:{req.pk}:{manager.pk}',
               subject_type='NeedsSurveyRequest', subject_id=req.pk,
               actor_username=actor.username)
        notified += 1
    return notified


def notify_training_review(need, actor):
    notified = 0
    users = User.objects.filter(is_active=True).prefetch_related('roles')
    for reviewer in users:
        if reviewer == actor or not reviewer.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            continue
        if not need_in_scope(reviewer, need):
            continue
        notify(reviewer, f'مراجعة احتياج تدريبي: {need.title}',
               f'{need.code} · {need.org_unit_name} · اعتمدته الجهة وبانتظار قرار التدريب.',
               reverse('training:need_detail', args=[need.pk]),
               category='Action', module='training', action_label='مراجعة الاحتياج',
               required_action='اعتماد أو رفض أو استفسار أو طلب استكمال الاحتياج',
               aggregate_key=f'NeedTrainingReview:{need.pk}:{reviewer.pk}',
               subject_type='TrainingNeed', subject_id=need.pk,
               actor_username=actor.username)
        notified += 1
    return notified


def notify_request_reviewers(req, cycle, actor):
    reviewers = request_review_users(req)
    for head in reviewers:
        notify(head, f'طلب حصر بانتظار اعتمادك: {req.title or req.pk}',
               f'{cycle.name} · {req.units.count()} وحدة · معتمد من {req.approver_org_unit_name}',
               f"{reverse('training:survey_detail', args=[cycle.pk])}?request={req.pk}",
               category='Action', module='training', action_label='اعتماد الطلب',
               required_action='مراجعة طلب الحصر واعتماده',
               recipient_reason='رئيس الوحدة المعتمدة',
               subject_type='NeedsSurveyRequest', subject_id=req.pk,
               actor_username=actor.username)
    return reviewers


def submit_ready_request(req, actor, http_request=None):
    with transaction.atomic():
        current = NeedsSurveyRequest.objects.select_for_update().select_related('cycle').get(pk=req.pk)
        if (current.status not in REQUEST_EDITABLE_STATUSES
                or not cycle_accepts_needs(current.cycle) or not request_is_ready(current)):
            return False, 0
        current.status = 'Submitted'
        current.submitted_by = actor.username
        current.submitted_at = timezone.now()
        current.reviewed_by = ''
        current.reviewed_at = None
        current.review_note = ''
        current.save(update_fields=[
            'status', 'submitted_by', 'submitted_at', 'reviewed_by', 'reviewed_at', 'review_note',
        ])
        unit_codes = list(current.units.values_list('org_unit_code', flat=True))
        need_ids = list(TrainingNeed.objects.filter(
            cycle=current.cycle, org_unit_code__in=unit_codes).values_list('pk', flat=True))
        complete_notifications('NeedsSurveyRequest', current.pk)
        for unit in current.units.all():
            complete_notifications('NeedsSurveyUnit', unit.pk)
        for need_id in need_ids:
            complete_notifications('TrainingNeed', need_id)
        reviewers = list(notify_request_reviewers(current, current.cycle, actor))
        audit(actor=actor, action='SurveyRequestSubmitted', module='training',
              entity='NeedsSurveyRequest', entity_id=current.pk,
              details=current.title, request=http_request)
    if not reviewers and http_request:
        messages.warning(http_request, 'تم إرسال الطلب دون إشعار لعدم وجود مستخدم مؤهل لاعتماده.')
    return True, len(reviewers)


def request_result_recipients(req):
    recipients = {target.pk: target for target in survey_unit_recipients(
        req.units.all(), include_managers=True)}
    if req.submitted_by:
        submitter = User.objects.filter(username=req.submitted_by, is_active=True).first()
        if submitter:
            recipients[submitter.pk] = submitter
    return recipients.values()


def _save_request_specs(http_request, cycle, specs, user):
    """يحفظ طلبات الحصر من المواصفات — إنشاء جديد أو تحديث Pending موجود
    مع مزامنة وحداته. يعيد عدد الطلبات المحفوظة."""
    if cycle.status == Statuses.CLOSED:
        messages.error(http_request, 'لا يمكن تعديل طلبات الحصر في عملية مغلقة.')
        return 0
    saved = 0
    for spec in specs:
        if not spec['codes']:
            continue
        approver = OrgUnit.objects.filter(code=spec['approver'], is_active=True).first()
        if not approver:
            messages.error(http_request, 'طلب حصر بلا وحدة معتمدة صحيحة — لم يُحفظ.')
            continue
        units_by_code = {
            unit.code: unit for unit in OrgUnit.objects.filter(
                code__in=spec['codes'], is_active=True)
        }
        missing = [code for code in spec['codes'] if code not in units_by_code]
        if missing:
            preview = '، '.join(missing[:3])
            suffix = '...' if len(missing) > 3 else ''
            messages.error(
                http_request,
                f'تعذر حفظ طلب الحصر: لم تُعتمد الوحدات {preview}{suffix} محليًا. أعد اختيارها من الدليل.',
            )
            continue
        existing_rows = list(annotate_unit_needs(
            NeedsSurveyUnit.objects.filter(
                cycle=cycle, org_unit_code__in=units_by_code)
            .select_related('request').prefetch_related('delegations')))
        blocked = [row for row in existing_rows
                   if row.request.status != 'Pending'
                   or row.no_needs or row.started_at or row.needs_count
                   or any(row.delegations.all())]
        if blocked:
            messages.error(http_request, 'تعذر تعديل أو نقل وحدات مرتبطة بطلب تجاوز الانتظار أو لديها بيانات أو تفويضات.')
            continue
        assignee = ''
        assignee_file = spec.get('assignee_file', '').strip()
        if assignee_file:
            target = User.objects.filter(employee_file_number=assignee_file, is_active=True).first()
            if target is None:
                messages.warning(http_request,
                                 f'الرقم الوظيفي {assignee_file} بلا حساب مستخدم نشط — لم يُسند مسؤول.')
            else:
                assignee = target.username
        req = None
        if spec.get('id'):
            req = NeedsSurveyRequest.objects.filter(
                pk=spec['id'], cycle=cycle, status='Pending').first()
            if req is None:
                messages.warning(http_request, 'تعذر تعديل طلب حصر — لم يعد بانتظار الإرسال.')
                continue
            blocker = _request_dependency_blocker(req, cycle)
            if blocker:
                messages.warning(http_request, f'تعذر تعديل «{req.title or req.pk}» — {blocker}')
                continue
        created = req is None
        manager_fields = {}
        if 'approver_manager_file' in spec:
            manager_fields = {
                'approver_manager_file_number': spec.get('approver_manager_file', ''),
                'approver_manager_name': spec.get('approver_manager_name', ''),
            }
        if created:
            req = NeedsSurveyRequest.objects.create(
                cycle=cycle, title=spec['title'],
                approver_org_unit_code=approver.code, approver_org_unit_name=approver.name,
                created_by=user, **manager_fields,
            )
        else:
            req.title = spec['title']
            req.approver_org_unit_code = approver.code
            req.approver_org_unit_name = approver.name
            for field, value in manager_fields.items():
                setattr(req, field, value)
            req.save(update_fields=['title', 'approver_org_unit_code', 'approver_org_unit_name',
                                    *manager_fields])
        new_codes = set(units_by_code)
        affected_units = []
        for code in dict.fromkeys(spec['codes']):
            unit = units_by_code[code]
            row, row_created = NeedsSurveyUnit.objects.get_or_create(
                cycle=cycle, org_unit_code=unit.code,
                defaults={
                    'request': req,
                    'org_unit_name': unit.name,
                    'manager_file_number': unit.manager_file_number,
                    'manager_name': unit.manager_name,
                    'include_sub_units': spec['include_sub_units'],
                    'assignee_username': assignee,
                },
            )
            changed = row_created
            if row.request_id != req.pk:
                row.request = req
                changed = True
            fields = ['request'] if changed else []
            if row.include_sub_units != spec['include_sub_units']:
                row.include_sub_units = spec['include_sub_units']
                fields.append('include_sub_units')
                changed = True
            if assignee and not row.assignee_username:
                row.assignee_username = assignee
                fields.append('assignee_username')
                changed = True
            if fields:
                row.save(update_fields=list(dict.fromkeys(fields)))
            if changed:
                affected_units.append(row)
        for old in req.units.exclude(org_unit_code__in=new_codes):
            has_needs = TrainingNeed.objects.filter(
                cycle=cycle, org_unit_code=old.org_unit_code).exists()
            if not old.no_needs and old.started_at is None and not has_needs and not old.delegations.exists():
                complete_notifications('NeedsSurveyUnit', old.pk)
                old.delete()
        if affected_units and cycle.status == Statuses.OPEN:
            notified = notify_unit_tasks(affected_units, cycle, user)
            if affected_units and not notified:
                messages.warning(http_request,
                                 'لم يُرسل إشعار للوحدات لعدم وجود مسؤول أو مدير بحساب مستخدم نشط.')
        audit(actor=user, action='SurveyRequestCreated' if created else 'SurveyRequestUpdated',
              module='training', entity='NeedsSurveyRequest', entity_id=req.pk,
              details=f'{cycle.code}: {req.title or req.pk}', request=http_request)
        saved += 1
    return saved


def request_head_users(req):
    """مستخدمو «رئيس الوحدة» المعتمدة: مدير الوحدة أو من يحمل دور مدير الوحدة."""
    unit = OrgUnit.objects.filter(code=req.approver_org_unit_code, is_active=True).first()
    if unit is None:
        return User.objects.none()
    users = User.objects.filter(org_unit__code=unit.code, is_active=True)
    heads = [u for u in users if
             (unit.manager_file_number and u.employee_file_number == unit.manager_file_number)
             or 'UnitManager' in u.role_codes]
    seen = {u.pk for u in heads}
    heads += [u for u in User.objects.filter(
        is_active=True, employee_file_number=req.approver_manager_file_number).exclude(
        pk__in=seen)] if req.approver_manager_file_number else []
    return heads


def request_review_users(req):
    heads = request_head_users(req)
    if heads:
        return heads
    return [user for user in User.objects.filter(is_active=True).prefetch_related('roles')
            if user.is_global and user.has_cap(Caps.TRAINING_NEEDS_REVIEW)]


def can_review_request(user, req) -> bool:
    return user in request_review_users(req)


def _request_status_tone(req):
    display_status = getattr(req, 'display_status', '')
    if display_status == 'قيد التسجيل':
        return 'info'
    return {
        'Pending': 'muted', 'Submitted': 'info',
        'Approved': 'ok', 'Returned': 'warn',
    }[req.status]


def request_display_status(req, units=None, needs_counts=None):
    if req.status != 'Pending':
        return req.get_status_display()
    units = list(req.units.all() if units is None else units)
    if needs_counts is None:
        needs_counts = dict(
            TrainingNeed.objects.filter(cycle_id=req.cycle_id).order_by()
            .values('org_unit_code').annotate(total=Count('pk'))
            .values_list('org_unit_code', 'total')
        )
    started = any(
        unit.started_at or unit.no_needs or needs_counts.get(unit.org_unit_code, 0)
        for unit in units
    )
    return 'قيد التسجيل' if started else 'لم يبدأ التسجيل'


def _request_dependency_blocker(req, cycle, needs_counts=None):
    if cycle.status == Statuses.CLOSED:
        return 'عملية الحصر مغلقة.'
    if req.status != 'Pending':
        return 'تجاوز الطلب مرحلة الانتظار.'
    units = list(req.units.all())
    if needs_counts is None:
        needs_counts = dict(
            TrainingNeed.objects.filter(
                cycle=cycle, org_unit_code__in=[unit.org_unit_code for unit in units],
            ).order_by().values('org_unit_code').annotate(total=Count('pk'))
            .values_list('org_unit_code', 'total')
        )
    if any(unit.started_at or unit.no_needs for unit in units):
        return 'به وحدات بدأت الإدخال أو سجلت عدم وجود احتياجات.'
    if any(needs_counts.get(unit.org_unit_code, 0) for unit in units):
        return 'به احتياجات مسجلة.'
    if any(unit.delegations.all() for unit in units):
        return 'به تفويضات قائمة.'
    return ''


def request_specs_context(cycle, user=None, include_empty=True):
    rows = []
    requests = cycle.requests.prefetch_related('units__delegations').all()
    needs_counts = dict(
        TrainingNeed.objects.filter(cycle=cycle).order_by().values('org_unit_code')
        .annotate(total=Count('pk')).values_list('org_unit_code', 'total')
    )
    if not include_empty and user is not None:
        scope = survey_unit_scope_q(user)
        visible_units = NeedsSurveyUnit.objects.filter(cycle=cycle)
        if scope is not None:
            visible_units = visible_units.filter(scope)
        visible_request_ids = set(visible_units.values_list('request_id', flat=True))
        requests = [req for req in requests if req.pk in visible_request_ids]
    for req in requests:
        units = list(req.units.all())
        if not units and not include_empty:
            continue
        can_review = req.status == 'Submitted' and (user is None or can_review_request(user, req))
        blocker = _request_dependency_blocker(req, cycle, needs_counts)
        rows.append({
            'request': req,
            'display_status': request_display_status(req, units, needs_counts),
            'units_count': len(units),
            'unit_codes': [u.org_unit_code for u in units],
            'unit_codes_json': json.dumps([u.org_unit_code for u in units]),
            'approver_json': json.dumps(req.approver_org_unit_code or ''),
            'include_sub': units[0].include_sub_units if units else True,
            'can_review': can_review,
            'editable': not blocker,
            'deletable': not blocker,
            'edit_blocker': blocker,
        })
    return rows


def _complete_request_notifications(req):
    complete_notifications('NeedsSurveyRequest', req.pk)
    for unit in req.units.all():
        complete_notifications('NeedsSurveyUnit', unit.pk)
        for delegation in unit.delegations.all():
            complete_notifications('NeedsSurveyDelegation', delegation.pk)


def _delete_pending_requests(http_request, cycle, user, pks):
    removed = 0
    for pk in pks:
        if not str(pk).isdigit():
            continue
        pk = int(pk)
        with transaction.atomic():
            req = NeedsSurveyRequest.objects.select_for_update().filter(
                pk=pk, cycle=cycle).prefetch_related('units__delegations').first()
            if req is None:
                continue
            blocker = _request_dependency_blocker(req, cycle)
            if blocker:
                messages.warning(http_request, f'تعذر حذف «{req.title or req.pk}» — {blocker}')
                continue
            title = req.title or f'طلب #{req.pk}'
            _complete_request_notifications(req)
            req.delete()
            audit(actor=user, action='SurveyRequestDeleted', module='training',
                  entity='NeedsSurveyRequest', entity_id=pk,
                  details=f'{cycle.code}: {title}', request=http_request, severity='warning')
            removed += 1
    if removed:
        messages.success(http_request, f'تم حذف {removed} طلب حصر معلق.')
    return removed


class SurveyListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'حصر-الاحتياجات'
    table_export_title = 'عمليات حصر الاحتياجات'
    table_audit_entity = 'NeedsSurveyCycle'
    table_search_fields = ['code', 'name', 'instructions']
    table_columns = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('name', 'العملية', sort_field='name'),
        Column('target_year', 'السنة', filter='none', align='end', sort_field='target_year'),
        Column('start_date', 'البداية', filter='none', align='end', sort_field='start_date'),
        Column('end_date', 'النهاية', filter='none', align='end', sort_field='end_date'),
        Column('units', 'الوحدات', filter='none', align='end', export=lambda o: len(o.units.all())),
        Column('needs', 'الاحتياجات', filter='none', align='end', export=lambda o: len(o.needs.all())),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return NeedsSurveyCycle.objects.prefetch_related(
            'requests', 'units__delegations', 'needs',
        ).order_by('-target_year', '-start_date')

    @staticmethod
    def _cycle_delete_blocker(cycle):
        if cycle.needs.exists():
            return 'توجد احتياجات مسجلة في العملية.'
        if any(req.status != 'Pending' for req in cycle.requests.all()):
            return 'توجد طلبات تجاوزت مرحلة الانتظار.'
        # استخدام prefetch_related المُحمَّل مسبقاً — لا N+1 هنا
        for req in cycle.requests.all():
            for unit in req.units.all():
                if unit.started_at or unit.no_needs or unit.delegations.all():
                    return 'توجد وحدات بدأت الإدخال أو سجلت عدم وجود احتياجات أو لديها تفويضات.'
        return ''

    def post(self, request, *args, **kwargs):
        if request.POST.get('action') != 'delete-cycle':
            raise PermissionDenied
        if not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            raise PermissionDenied
        cycle_pk = request.POST.get('cycle', '')
        if not cycle_pk.isdigit():
            messages.error(request, 'عملية الحصر المحددة غير صحيحة.')
            return redirect('training:needs_surveys')
        with transaction.atomic():
            cycle = get_object_or_404(
                NeedsSurveyCycle.objects.select_for_update().prefetch_related(
                    'requests__units__delegations', 'needs'),
                pk=cycle_pk,
            )
            blocker = self._cycle_delete_blocker(cycle)
            if blocker:
                messages.error(request, f'تعذر حذف عملية الحصر — {blocker}')
                return redirect('training:needs_surveys')
            code, name = cycle.code, cycle.name
            complete_notifications('NeedsSurveyCycle', cycle.pk)
            for req in cycle.requests.all():
                _complete_request_notifications(req)
            audit(actor=request.user, action='SurveyCycleDeleted', module='training',
                  entity='NeedsSurveyCycle', entity_id=cycle.pk,
                  details=f'{code}: {name}', request=request, severity='warning')
            cycle.delete()
        messages.success(request, 'تم حذف عملية الحصر وطلباتها ووحداتها.')
        return redirect('training:needs_surveys')

    def get_row_url(self, obj):
        return reverse('training:survey_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        actions = [{'label': 'فتح', 'icon': 'eye', 'url': reverse('training:survey_detail', args=[obj.pk])}]
        if self.request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            actions.append({'label': 'إدارة', 'icon': 'edit', 'modal': True,
                            'url': reverse('training:survey_edit', args=[obj.pk])})
            if not self._cycle_delete_blocker(obj):
                actions.append({
                    'label': 'حذف', 'icon': 'trash', 'tone': 'danger', 'show_label': True,
                    'post': 'delete-cycle', 'post_fields': {'cycle': obj.pk},
                    'confirm': 'سيتم حذف عملية الحصر وطلباتها ووحداتها نهائيًا. متابعة؟',
                })
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='حصر الاحتياجات', page_subtitle='فتح عمليات الحصر ومتابعة استجابة الوحدات',
            page_icon='clipboard', create_url=reverse('training:survey_create'),
            can_create=self.request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW),
        )
        return context


class SurveyCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_NEEDS_REVIEW
    model = NeedsSurveyCycle
    template_name = 'training/survey_form.html'
    fragment_template = 'training/partials/survey_form_fragment.html'

    def get_form_class(self):
        return survey_form_class()

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        specs = _parse_request_specs(self.request)
        if specs:
            saved = _save_request_specs(self.request, self.object, specs, self.request.user)
            if saved:
                messages.success(self.request, f'تم إنشاء {saved} طلب حصر ضمن العملية.')
        audit(actor=self.request.user, action='Create', module='training', entity='NeedsSurveyCycle',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم إنشاء عملية الحصر.')
        return response

    def get_success_url(self):
        return reverse('training:survey_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.request.breadcrumb_chain = [
            {'label': 'عمليات حصر الاحتياجات', 'url': reverse('training:needs_surveys')},
            {'label': 'عملية حصر جديدة'},
        ]
        context.update(page_title='عملية حصر جديدة', page_subtitle='السنة وطلبات الحصر المستهدفة وتعليمات الحصر',
                       page_icon='clipboard', back_url=reverse('training:needs_surveys'),
                       existing_requests=[])
        return context


class SurveyUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_NEEDS_REVIEW
    model = NeedsSurveyCycle
    template_name = 'training/survey_form.html'
    fragment_template = 'training/partials/survey_form_fragment.html'
    context_object_name = 'object'

    def get_form_class(self):
        return survey_form_class()

    def get_success_url(self):
        return reverse('training:survey_detail', args=[self.object.pk])

    def form_valid(self, form):
        response = super().form_valid(form)
        del_pks = set(self.request.POST.getlist('req_del'))
        specs = [s for s in _parse_request_specs(self.request)
                 if not (s.get('id') and str(s['id']) in del_pks)]
        if specs:
            saved = _save_request_specs(self.request, self.object, specs, self.request.user)
            if saved:
                messages.success(self.request, f'تم حفظ {saved} طلب حصر ضمن العملية.')
        if del_pks:
            _delete_pending_requests(self.request, self.object, self.request.user, del_pks)
        audit(actor=self.request.user, action='Update', module='training', entity='NeedsSurveyCycle',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم تحديث عملية الحصر.')
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.request.breadcrumb_chain = [
            {'label': 'عمليات حصر الاحتياجات', 'url': reverse('training:needs_surveys')},
            {'label': self.object.name, 'url': reverse('training:survey_detail', args=[self.object.pk])},
            {'label': 'إدارة عملية الحصر'},
        ]
        context.update(page_title='إدارة عملية الحصر', page_subtitle=str(self.object), page_icon='clipboard',
                       back_url=reverse('training:survey_detail', args=[self.object.pk]),
                       existing_requests=request_specs_context(self.object, self.request.user))
        return context


def _status_tone(status):
    """لون موحّد لحالات الطلبات والوحدات والاحتياجات في الجداول."""
    return {
        'Approved': 'ok', 'Closed': 'ok', 'NeedConverted': 'ok', 'Executed': 'ok',
        'Submitted': 'info', 'NeedSent': 'info', 'PendingReview': 'info',
        'InProgress': 'info', 'PlannedExecution': 'info',
        'Returned': 'warn', 'NeedReturned': 'warn', 'NeedInquiry': 'warn',
        'NeedExcluded': 'danger',
    }.get(status, 'muted')


def _request_needs_url(unit):
    return f"{reverse('training:survey_needs_table', args=[unit.cycle_id])}?request={unit.request_id}"


def _unit_needs_url(unit):
    return f"{reverse('training:survey_needs_table', args=[unit.cycle_id])}?unit={unit.pk}"


def _need_summary(unit):
    if unit.no_needs and unit.needs_count == 0:
        return 'لا توجد احتياجات'
    if unit.needs_count == 0:
        return 'لم يبدأ التسجيل'
    if unit.blocked_needs_count:
        return 'يحتاج استكمالًا'
    return 'التسجيل مكتمل'


def _need_summary_tone(unit):
    if unit.needs_count == 0:
        return 'muted'
    return 'warn' if unit.blocked_needs_count else 'ok'


def _summary_values(values):
    unique = list(dict.fromkeys(
        ' '.join(str(value).split()) for value in values if value and str(value).strip()
    ))
    visible = [Truncator(value).chars(90) for value in unique[:2]]
    if len(unique) > 2:
        visible.append(f'+{len(unique) - 2} أخرى')
    return ' · '.join(visible) or '—'


def _registration_summaries(units, cycle):
    codes = {unit.org_unit_code for unit in units if unit.needs_count}
    needs_by_unit = defaultdict(list)
    if codes:
        needs = (TrainingNeed.objects.filter(cycle=cycle, org_unit_code__in=codes)
                 .select_related('category', 'proposed_program')
                 .order_by('-created_at', '-pk'))
        for need in needs:
            needs_by_unit[need.org_unit_code].append(need)
    priority_order = {NameOf.HIGH: 0, NameOf.MEDIUM: 1, NameOf.LOW: 2}
    summaries = {}
    for unit in units:
        unit_needs = needs_by_unit.get(unit.org_unit_code, [])
        priority_code = min(
            (need.final_priority or need.priority for need in unit_needs),
            key=lambda code: priority_order.get(code, 99), default='',
        )
        summaries[unit.pk] = {
            'needs_count': len(unit_needs),
            'skills': _summary_values(need.skill_description for need in unit_needs),
            'categories': _summary_values(need.category.name for need in unit_needs if need.category),
            'programs': _summary_values(
                need.proposed_program.name for need in unit_needs if need.proposed_program),
            'target_count': sum(need.target_count for need in unit_needs),
            'priority_label': dict(PRIORITY_CHOICES).get(priority_code, priority_code or '—'),
        }
        if unit_needs and summaries[unit.pk]['skills'] == '—':
            summaries[unit.pk]['skills'] = 'لم تُحدد المهارة'
    return summaries


def _attach_registration_summaries(units, cycle):
    summaries = _registration_summaries(units, cycle)
    for unit in units:
        unit.registration_summary = summaries[unit.pk]
    return units


def _registration_summary_sub(unit):
    if not unit.needs_count:
        return ''
    summary = unit.registration_summary
    multiple = summary['needs_count'] > 1
    fields = [
        f"المهارة: {summary['skills']}",
        f"التصنيف: {summary['categories']}",
        f"البرنامج: {summary['programs']}",
    ]
    return format_html(
        '{}<br>{}: {} · {}: {}',
        ' · '.join(fields),
        'إجمالي العدد المستهدف' if multiple else 'العدد المستهدف', summary['target_count'],
        'أعلى أولوية' if multiple else 'الأولوية', summary['priority_label'],
    )


def _registration_summary_export(unit):
    status = _need_summary(unit)
    if not unit.needs_count:
        return status
    summary = unit.registration_summary
    multiple = summary['needs_count'] > 1
    return '\n'.join([
        status,
        f"المهارة: {summary['skills']}",
        f"التصنيف: {summary['categories']}",
        f"البرنامج: {summary['programs']}",
        f"{'إجمالي العدد المستهدف' if multiple else 'العدد المستهدف'}: {summary['target_count']}",
        f"{'أعلى أولوية' if multiple else 'الأولوية'}: {summary['priority_label']}",
    ])


def _survey_manager_access(user, cycle):
    if user.employee_file_number:
        if cycle.units.filter(manager_file_number=user.employee_file_number).exists():
            return True
        managed_approvers = OrgUnit.objects.filter(
            manager_file_number=user.employee_file_number).values('code')
        if cycle.requests.filter(approver_org_unit_code__in=managed_approvers).exists():
            return True
    return bool(
        user.org_unit_id and 'UnitManager' in user.role_codes
        and cycle.requests.filter(approver_org_unit_code=user.org_unit.code).exists()
    )


@lru_cache(maxsize=512)
def _user_display(username):
    """الاسم المعروض لمستخدم — كاش قصير لأن الأسماء تتكرر عبر صفوف الجدول."""
    user = User.objects.filter(username=username).only('username', 'full_name').first()
    return (user.display_name or user.username) if user else username


def _unit_assignee_display(unit):
    if unit.assignee_username:
        return _user_display(unit.assignee_username)
    return 'لم يُسند' if unit.request.status == 'Pending' else '—'


def _unit_assignee_sub(unit):
    parts = []
    if unit.manager_file_number:
        parts.append(f'مدير: {unit.manager_name or unit.manager_file_number}')
    if not unit.assignee_username and unit.request.submitted_by:
        parts.append(f'أرسله: {_user_display(unit.request.submitted_by)}')
    return ' · '.join(parts)


class SurveyDetailView(CapabilityRequiredMixin, TableMixin):
    any_capabilities = (
        Caps.TRAINING_NEEDS_ENTER, Caps.TRAINING_NEEDS_REVIEW,
        Caps.TRAINING_SUPERVISE, Caps.TRAINING_REPORTS,
    )
    template_name = 'training/survey_detail.html'
    context_object_name = 'units'
    table_actions_dropdown = True

    @property
    def table_export_name(self):
        return f'وحدات-حصر-{self.get_cycle().code}'

    @property
    def table_export_title(self):
        return f'وحدات حصر الاحتياجات — {self.get_cycle().name} ({self.get_cycle().code})'
    table_audit_entity = 'NeedsSurveyUnit'
    table_search_fields = [
        'request__code', 'org_unit_name', 'manager_name', 'assignee_username',
        'request__title', 'request__review_note', 'request__approver_org_unit_name',
    ]
    table_columns = [
        Column('request__code', 'كود الطلب', filter='text',
               filter_field=['request__code', 'request__title'],
               sort_field='request__code', url=_request_needs_url,
               export=lambda u: u.request.code),
        Column('org_unit_name', 'الوحدة', sort_field='org_unit_name',
               url=_unit_needs_url),
        Column('request__approver_org_unit_name', 'جهة الاعتماد', filter='text',
               filter_field='request__approver_org_unit_name',
               sort_field='request__approver_org_unit_name',
               export=lambda u: u.request.approver_org_unit_name or '—'),
        Column('assignee_username', 'مسؤول الإدخال', filter='text',
               filter_field='assignee_username', sort_field='assignee_username',
               export=_unit_assignee_display, sub=_unit_assignee_sub),
        Column('need_summary', 'ملخص التسجيل', filter='none',
               export=_registration_summary_export, url=_unit_needs_url),
        Column('status', 'الحالة', filter='select', filter_field='request__status',
               sort_field='request__status',
               export=lambda u: getattr(u.request, 'display_status', u.request.get_status_display()),
               tone=lambda u: _request_status_tone(u.request),
               sub=lambda u: u.request.review_note),
        Column('actions', '', filter='none', exportable=False),
    ]

    def has_required_capability(self, user):
        if super().has_required_capability(user):
            return True
        return _survey_manager_access(user, self.get_cycle())

    def get_cycle(self):
        if not hasattr(self, '_cycle'):
            self._cycle = get_object_or_404(NeedsSurveyCycle, pk=self.kwargs['pk'])
        return self._cycle

    def get_base_queryset(self):
        cycle = self.get_cycle()
        user = self.request.user
        queryset = (NeedsSurveyUnit.objects.filter(cycle=cycle)
                    .select_related('request')
                    .prefetch_related('delegations')
                    .order_by('request_id', 'org_unit_name'))
        queryset = annotate_unit_needs(queryset)
        scope = survey_unit_scope_q(user)
        if scope is not None:
            queryset = queryset.filter(scope)
        unit_pk = self.request.GET.get('unit', '').strip()
        request_pk = self.request.GET.get('request', '').strip()
        if unit_pk.isdigit():
            queryset = queryset.filter(pk=unit_pk)
        if request_pk.isdigit():
            queryset = queryset.filter(request_id=request_pk)
        return queryset

    def _request_statuses(self):
        if not hasattr(self, '_request_display_statuses'):
            rows = request_specs_context(self.get_cycle(), self.request.user, include_empty=False)
            self._request_display_statuses = {
                row['request'].pk: row['display_status'] for row in rows
            }
        return self._request_display_statuses

    def get_row_cells(self, obj):
        obj.request.display_status = self._request_statuses().get(
            obj.request_id, obj.request.get_status_display())
        return super().get_row_cells(obj)

    def prepare_table_rows(self, rows):
        statuses = self._request_statuses()
        for unit in rows:
            unit.request.display_status = statuses.get(
                unit.request_id, unit.request.get_status_display())
        return _attach_registration_summaries(rows, self.get_cycle())

    def get_column_options(self, column):
        if column.key == 'status':
            labels = {'Pending': 'بانتظار التسجيل أو قيده'}
            field = NeedsSurveyRequest._meta.get_field('status')
            return [
                {'value': value, 'label': labels.get(value, label)}
                for value, label in field.choices
            ]
        return super().get_column_options(column)

    def get_row_actions(self, obj):
        unit, user = obj, self.request.user
        actions = []
        if (user.has_cap(Caps.TRAINING_NEEDS_REVIEW)
                and unit.request_id in getattr(self, '_editable_request_ids', set())):
            actions.append({
                'label': 'تعديل الطلب', 'icon': 'edit', 'show_label': True,
                'modal_open': f'req-edit-{unit.request_id}',
            })
            if unit.request_id in getattr(self, '_deletable_request_ids', set()):
                actions.append({
                    'label': 'حذف الطلب', 'icon': 'trash', 'tone': 'danger',
                    'show_label': True, 'post': 'delete-request',
                    'post_fields': {'req': unit.request_id},
                    'confirm': 'سيتم حذف طلب الحصر ووحداته نهائيًا. متابعة؟',
                })
        if unit.request_id in getattr(self, '_reviewable_request_ids', set()):
            actions.append({
                'label': 'اعتماد الطلب', 'icon': 'check', 'tone': 'ok',
                'show_label': True, 'post': 'approve-request',
                'post_fields': {'req': unit.request_id},
                'confirm': 'اعتماد الطلب يعني اعتماد كل الاحتياجات المرسلة لوحداته. متابعة؟',
            })
            actions.append({
                'label': 'إرجاع الطلب', 'icon': 'refresh', 'show_label': True,
                'modal_open': f'req-return-{unit.request_id}',
            })
        if _can_manage_unit(user, unit) and unit_accepts_assignment(unit):
            actions.append({'label': 'تعيين المسؤول', 'icon': 'usercheck', 'show_label': True,
                            'modal_open': f'assign-{unit.pk}'})
            actions.append({'label': 'التفويضات', 'icon': 'users', 'show_label': True,
                            'modal_open': f'delegate-{unit.pk}'})
        if (user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                and can_enter_need_unit(user, unit.cycle_id, unit.org_unit_code)
                and cycle_accepts_needs(unit.cycle)
                and unit.request.status in REQUEST_EDITABLE_STATUSES):
            if not unit.no_needs:
                actions.append({
                    'label': 'تسجيل احتياج', 'icon': 'plus', 'show_label': True, 'modal': True,
                    'url': f"{reverse('training:need_create')}?unit={unit.pk}",
                })
            if not unit.no_needs and unit.needs_count == 0:
                actions.append({'label': 'لا توجد احتياجات', 'icon': 'ban', 'tone': 'warn',
                                'show_label': True, 'post': 'no-needs',
                                'post_fields': {'unit': unit.pk},
                                'confirm': 'سيتم تسجيل عدم وجود احتياجات لهذه الوحدة. متابعة؟'})
            elif unit.no_needs and unit.needs_count == 0:
                actions.append({'label': 'إعادة فتح الوحدة', 'icon': 'refresh',
                                'show_label': True, 'post': 'reopen-unit',
                                'post_fields': {'unit': unit.pk},
                                'confirm': 'سيتم فتح الوحدة لتسجيل احتياجات. متابعة؟'})
        actions.append({
            'label': 'عرض الاحتياجات', 'icon': 'list', 'show_label': True,
            'url': _unit_needs_url(unit),
        })
        actions.append({'label': 'السجل الزمني', 'icon': 'clock',
                        'url': reverse('training:timeline', args=['unit', unit.pk])})
        return actions

    def get_context_data(self, **kwargs):
        cycle = self.get_cycle()
        self.request.breadcrumb_chain = [
            {'label': 'عمليات حصر الاحتياجات', 'url': reverse('training:needs_surveys')},
            {'label': cycle.name},
        ]
        user = self.request.user
        units = cycle.units.all()
        needs = cycle.needs.all()
        unit_scope = survey_unit_scope_q(user)
        need_scope = training_need_scope_q(user)
        if unit_scope is not None:
            units = units.filter(unit_scope)
        if need_scope is not None:
            needs = needs.filter(need_scope)
        total_units = units.count()
        needs_count = needs.count()
        can_manage = user.has_cap(Caps.TRAINING_NEEDS_REVIEW)
        request_rows = request_specs_context(cycle, user, include_empty=False)
        self._request_display_statuses = {
            row['request'].pk: row['display_status'] for row in request_rows
        }
        self._reviewable_request_ids = {
            row['request'].pk for row in request_rows if row['can_review']
        }
        self._editable_request_ids = {
            row['request'].pk for row in request_rows if row['editable']
        }
        self._deletable_request_ids = {
            row['request'].pk for row in request_rows if row['deletable']
        }
        pending_units = annotate_unit_needs(units).filter(
            no_needs=False, request__status__in=REQUEST_EDITABLE_STATUSES,
        ).filter(Q(needs_count=0) | Q(blocked_needs_count__gt=0)).count()
        context = super().get_context_data(**kwargs)
        page_units = list(context.get('object_list', []))
        assignees = {u.username: u for u in User.objects.filter(
            username__in=[u.assignee_username for u in page_units if u.assignee_username])}
        for unit in page_units:
            unit.can_delegate = _can_manage_unit(user, unit) and unit_accepts_assignment(unit)
            assignee = assignees.get(unit.assignee_username)
            unit.assignee_file = assignee.employee_file_number if assignee else ''
            unit.assignee_name = (assignee.display_name or assignee.username) if assignee else ''
        for row in context['table_rows']:
            summary_cell = next(cell for cell in row['cells'] if cell['key'] == 'need_summary')
            summary_cell['value'] = _need_summary(row['obj'])
            summary_cell['tone'] = _need_summary_tone(row['obj'])
            summary_cell['sub'] = _registration_summary_sub(row['obj'])
            summary_cell['raw'] = ''
        context.update(
            cycle=cycle, units=page_units, requests=request_rows,
            units_count=total_units, needs_count=needs_count,
            pending_units_count=pending_units,
            accepting_needs=cycle_accepts_needs(cycle),
            page_title='حصر الاحتياجات',
            page_subtitle='متابعة طلبات الحصر واستجابة الوحدات',
            page_icon='clipboard', can_manage=can_manage,
            can_add_request=can_manage and cycle.status != Statuses.CLOSED,
            can_close_cycle=(can_manage and cycle.status == Statuses.OPEN
                             and not cycle.requests.filter(
                                 status__in=REQUEST_UNFINISHED_STATUSES).exists()),
        )
        return context

    def post(self, request, pk):
        cycle = get_object_or_404(NeedsSurveyCycle, pk=pk)
        action = request.POST.get('action', '')
        if action in {'add-delegate', 'remove-delegate'}:
            return self._delegation(request, cycle, action)
        if action == 'assign-unit':
            return self._assign_unit(request, cycle)
        if action in {'no-needs', 'reopen-unit'}:
            return self._unit_action(request, cycle, action)
        if action in {'open', 'close'}:
            return self._set_cycle_status(request, cycle, action)
        req_pk = request.POST.get('req', '')
        if action in {'approve-request', 'return-request', 'edit-request', 'delete-request'} and not req_pk.isdigit():
            messages.error(request, 'طلب الحصر المحدد غير صحيح.')
            return redirect('training:survey_detail', pk=cycle.pk)
        request_review = action in {'approve-request', 'return-request'}
        if request_review:
            req = get_object_or_404(NeedsSurveyRequest, pk=req_pk, cycle=cycle)
            if not can_review_request(request.user, req):
                raise PermissionDenied('الاعتماد متاح لرئيس الوحدة المعتمدة فقط.')
            if action == 'approve-request':
                return self._approve_request(request, cycle, req)
            return self._return_request(request, cycle, req)
        if not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            raise PermissionDenied
        if action in {'add-request', 'edit-request'}:
            if cycle.status == Statuses.CLOSED:
                messages.error(request, 'لا يمكن تعديل طلبات حصر مغلق.')
                return redirect('training:survey_detail', pk=cycle.pk)
            req = None
            if action == 'edit-request':
                req = get_object_or_404(
                    NeedsSurveyRequest, pk=req_pk, cycle=cycle)
            spec = _single_request_spec(request, req.pk if req else None)
            if not spec['codes']:
                messages.error(request, 'اختر وحدة واحدة على الأقل للطلب.')
            elif not spec['approver']:
                messages.error(request, 'اختر الوحدة المسؤولة عن اعتماد الطلب.')
            else:
                saved = _save_request_specs(request, cycle, [spec], request.user)
                if saved:
                    messages.success(
                        request,
                        'تم حفظ طلب الحصر.' if action == 'edit-request' else 'تم إنشاء طلب الحصر.',
                    )
        elif action == 'delete-request':
            _delete_pending_requests(
                request, cycle, request.user, [req_pk])
        elif action == 'remind':
            pending = annotate_unit_needs(cycle.units.filter(
                no_needs=False, request__status__in=REQUEST_EDITABLE_STATUSES,
            ).select_related('request')).filter(
                Q(needs_count=0) | Q(blocked_needs_count__gt=0))
            recipients = survey_unit_recipients(pending)
            for user in recipients:
                notify(user, f'تذكير بحصر الاحتياجات: {cycle.name}',
                       f'الموعد النهائي {cycle.end_date:%d/%m/%Y}',
                       reverse('training:my_needs_tasks'), category='Action', module='training',
                       action_label='تسجيل الاحتياجات', required_action='إكمال إدخال احتياجات الوحدات',
                       aggregate_key=f'survey-reminder-{cycle.pk}-{user.pk}',
                       subject_type='NeedsSurveyCycle', subject_id=cycle.pk,
                       actor_username=request.user.username)
            messages.success(request, f'تم إرسال {len(recipients)} تذكيرًا.')
        else:
            raise PermissionDenied
        return redirect('training:survey_detail', pk=cycle.pk)

    def _approve_request(self, request, cycle, req):
        back = reverse('training:survey_detail', args=[cycle.pk])
        with transaction.atomic():
            current = NeedsSurveyRequest.objects.select_for_update().select_related(
                'cycle').prefetch_related('units').get(pk=req.pk, cycle=cycle)
            if not can_review_request(request.user, current):
                raise PermissionDenied('الاعتماد متاح لرئيس الوحدة المعتمدة فقط.')
            if (current.status != 'Submitted' or not current.submitted_at
                    or not request_is_ready(current)):
                messages.error(request, 'لا يمكن اعتماد الطلب قبل اكتمال وحداته وإرساله.')
                return redirect(back)
            unit_codes = list(current.units.values_list('org_unit_code', flat=True))
            needs = list(TrainingNeed.objects.select_for_update().filter(
                cycle=current.cycle, org_unit_code__in=unit_codes, status=Statuses.NEED_SENT,
                submitted_at__lte=current.submitted_at))
            delegated_pairs = set(NeedsSurveyDelegation.objects.filter(
                survey_unit__cycle=current.cycle).values_list('survey_unit__org_unit_code', 'username'))
            delegated_count = sum((need.org_unit_code, need.submitted_by) in delegated_pairs
                                  for need in needs)
            reviewed_at = timezone.now()
            for need in needs:
                need.status = Statuses.NEED_PENDING_REVIEW
                need.reviewed_by = request.user.username
                need.reviewed_at = reviewed_at
                need.review_reason = 'اعتماد الجهة — محال لمراجعة التدريب'
                need.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_reason'])
            approved_count = len(needs)
            current.status = 'Approved'
            current.reviewed_by = request.user.username
            current.reviewed_at = reviewed_at
            current.review_note = request.POST.get('note', '').strip()[:1000]
            current.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])
            complete_notifications('NeedsSurveyRequest', current.pk)
            for unit in current.units.all():
                complete_notifications('NeedsSurveyUnit', unit.pk)
            for need in needs:
                complete_notifications('TrainingNeed', need.pk)
                notify_training_review(need, request.user)
            for target in request_result_recipients(current):
                notify(target, f'اعتماد طلب حصر: {current.title or current.pk}',
                       f'تم اعتماد الجهة وإحالة {approved_count} احتياجًا لمراجعة التدريب.',
                       f'{back}?request={current.pk}', category='Info', module='training',
                       recipient_reason='مسؤول أو مقدم طلب الحصر',
                       subject_type='NeedsSurveyRequest', subject_id=current.pk,
                       actor_username=request.user.username)
            audit(actor=request.user, action='SurveyRequestApproved', module='training',
                  entity='NeedsSurveyRequest', entity_id=current.pk,
                  details=f'{current.cycle.code}: {current.title} · {approved_count} احتياج · '
                          f'{delegated_count} سجله مفوض', request=request)
        messages.success(request, f'تم اعتماد الجهة وإحالة {approved_count} احتياجًا لمراجعة التدريب.')
        return redirect(f'{back}?request={current.pk}')

    def _return_request(self, request, cycle, req):
        back = reverse('training:survey_detail', args=[cycle.pk])
        note = request.POST.get('note', '').strip()
        if not note:
            messages.error(request, 'سبب الإرجاع مطلوب.')
            return redirect(back)
        with transaction.atomic():
            current = NeedsSurveyRequest.objects.select_for_update().select_related(
                'cycle').prefetch_related('units').get(pk=req.pk, cycle=cycle)
            if not can_review_request(request.user, current):
                raise PermissionDenied('الإرجاع متاح لرئيس الوحدة المعتمدة فقط.')
            if current.status != 'Submitted':
                messages.error(request, 'لا يمكن إرجاع الطلب في حالته الحالية.')
                return redirect(back)
            current.status = 'Returned'
            current.reviewed_by = request.user.username
            current.reviewed_at = timezone.now()
            current.review_note = note[:1000]
            current.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])
            complete_notifications('NeedsSurveyRequest', current.pk)
            for target in request_result_recipients(current):
                notify(target, f'إرجاع طلب حصر: {current.title or current.pk}',
                       f'تم إرجاع طلب الحصر في دورة {cycle.name}. السبب: {note}',
                       f'{back}?request={current.pk}', category='Action', module='training',
                       action_label='مراجعة الطلب', required_action='مراجعة سبب الإرجاع وتعديل البيانات',
                       recipient_reason='مسؤول أو مقدم طلب الحصر',
                       subject_type='NeedsSurveyRequest', subject_id=current.pk,
                       actor_username=request.user.username)
            audit(actor=request.user, action='SurveyRequestReturned', module='training',
                  entity='NeedsSurveyRequest', entity_id=current.pk,
                  details=f'{current.title}: {note}', request=request, severity='warning')
        messages.success(request, 'تم إرجاع طلب الحصر.')
        return redirect(f'{back}?request={current.pk}')

    def _unit_action(self, request, cycle, action):
        unit = get_object_or_404(NeedsSurveyUnit, pk=request.POST.get('unit'), cycle=cycle)
        if not request.user.has_cap(Caps.TRAINING_NEEDS_ENTER) or not can_enter_need_unit(
                request.user, unit.cycle_id, unit.org_unit_code):
            raise PermissionDenied
        back = reverse('training:survey_detail', args=[cycle.pk])
        if not cycle_accepts_needs(cycle) or unit.request.status not in {'Pending', 'Returned'}:
            messages.error(request, 'لا يمكن تعديل الوحدة في حالة الحصر أو الطلب الحالية.')
            return redirect(back)
        needs = TrainingNeed.objects.filter(cycle=cycle, org_unit_code=unit.org_unit_code)
        if action == 'no-needs':
            if unit.no_needs or needs.exists():
                messages.error(request, 'يمكن تسجيل عدم وجود احتياجات فقط لوحدة لم تُسجّل فيها احتياجات.')
                return redirect(back)
            unit.no_needs = True
            audit_action = 'SurveyUnitNoNeeds'
            message = 'تم تسجيل عدم وجود احتياجات للوحدة.'
        else:
            if not unit.no_needs or needs.exists():
                messages.error(request, 'لا يمكن إعادة فتح الوحدة في حالتها الحالية.')
                return redirect(back)
            unit.no_needs = False
            audit_action = 'SurveyUnitReopened'
            message = 'تم إعادة فتح الوحدة لتسجيل الاحتياجات.'
        request_submitted = False
        with transaction.atomic():
            if unit.started_at is None:
                unit.started_at = timezone.now()
            unit.save(update_fields=['no_needs', 'started_at'])
            complete_notifications('NeedsSurveyUnit', unit.pk)
            if action == 'reopen-unit':
                notify_unit_tasks([unit], cycle, request.user)
            else:
                request_submitted, _ = submit_ready_request(unit.request, request.user, request)
            audit(actor=request.user, action=audit_action, module='training', entity='NeedsSurveyUnit',
                  entity_id=unit.pk, details=f'{cycle.code} · {unit.org_unit_name}', request=request)
        if request_submitted:
            message += ' وأُرسل طلب الحصر تلقائيًا لاعتماد الجهة.'
        messages.success(request, message)
        return redirect(f'{back}?unit={unit.pk}')

    def _set_cycle_status(self, request, cycle, action):
        if not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            raise PermissionDenied
        back = reverse('training:survey_detail', args=[cycle.pk])
        if action == 'open' and cycle.status == Statuses.OPEN:
            messages.info(request, 'عملية الحصر مفتوحة بالفعل.')
            return redirect(back)
        if action == 'close':
            if cycle.status != Statuses.OPEN:
                messages.error(request, 'عملية الحصر مغلقة بالفعل.')
                return redirect(back)
            if cycle.requests.filter(status__in=REQUEST_UNFINISHED_STATUSES).exists():
                messages.error(request, 'أرسل أو أكمل جميع طلبات الحصر قبل إغلاق العملية.')
                return redirect(back)
        with transaction.atomic():
            cycle.status = Statuses.OPEN if action == 'open' else Statuses.CLOSED
            cycle.save(update_fields=['status'])
            if action == 'open':
                notify_unit_tasks(
                    cycle.units.filter(
                        no_needs=False, request__status__in=REQUEST_EDITABLE_STATUSES,
                    ).select_related('request'), cycle, request.user)
            else:
                complete_notifications('NeedsSurveyCycle', cycle.pk)
            audit(actor=request.user, action=f'Survey{action.title()}', module='training',
                  entity='NeedsSurveyCycle', entity_id=cycle.pk, details=cycle.code, request=request)
        messages.success(request, 'تم تحديث حالة عملية الحصر.')
        return redirect(back)

    def _delegation(self, request, cycle, action):
        """إدارة تفويض إدخال الاحتياجات على وحدة داخل عملية الحصر."""
        back = reverse('training:survey_detail', args=[cycle.pk])
        unit = get_object_or_404(NeedsSurveyUnit, pk=request.POST.get('unit'), cycle=cycle)
        if not _can_manage_unit(request.user, unit):
            raise PermissionDenied('إدارة التفويضات متاحة لمسؤول الوحدة أو مراجع الاحتياجات.')
        if not unit_accepts_assignment(unit):
            messages.error(request, 'لا يمكن إدارة التفويضات بعد بدء مراجعة الوحدة أو إغلاق الحصر.')
            return redirect(back)
        if action == 'remove-delegate':
            delegation = get_object_or_404(
                NeedsSurveyDelegation, pk=request.POST.get('delegation'), survey_unit=unit)
            name = delegation.full_name or delegation.username
            delegate = User.objects.filter(username=delegation.username, is_active=True).first()
            complete_notifications('NeedsSurveyDelegation', delegation.pk)
            if delegate:
                complete_notifications('NeedsSurveyUnit', unit.pk, users=[delegate])
            delegation.delete()
            audit(actor=request.user, action='NeedsDelegationRemoved', module='training',
                  entity='NeedsSurveyDelegation', entity_id=delegation.pk,
                  details=f'{cycle.code} · {unit.org_unit_name} · {name}', request=request,
                  severity='warning')
            messages.success(request, f'تم سحب تفويض {name}.')
            return redirect(back)
        file_number = request.POST.get('delegate_file_number', '').strip()
        if not file_number:
            messages.error(request, 'حدد الموظف المفوض برقمه الوظيفي.')
            return redirect(back)
        target = User.objects.filter(employee_file_number=file_number, is_active=True).first()
        if target is None:
            messages.error(request, 'لا يوجد حساب مستخدم نشط بهذا الرقم الوظيفي.')
            return redirect(back)
        if target.username == request.user.username:
            messages.error(request, 'لا يمكنك تفويض نفسك.')
            return redirect(back)
        if unit.assignee_username == target.username:
            messages.info(request, 'هذا المستخدم هو المسؤول الأساسي عن الوحدة بالفعل.')
            return redirect(back)
        delegation, created = NeedsSurveyDelegation.objects.get_or_create(
            survey_unit=unit, username=target.username,
            defaults={'full_name': target.display_name or target.username,
                      'created_by': request.user.username})
        if not created:
            messages.info(request, 'هذا المستخدم مفوض بالفعل على هذه الوحدة.')
            return redirect(back)
        audit(actor=request.user, action='NeedsDelegationCreated', module='training',
              entity='NeedsSurveyDelegation', entity_id=delegation.pk,
              details=f'{cycle.code} · {unit.org_unit_name} · {target.username}', request=request)
        if cycle.status == Statuses.OPEN:
            notify(target, f'تفويض إدخال احتياجات: {cycle.name}',
                   f'فُوّضت بإدخال احتياجات وحدة {unit.org_unit_name} ضمن عملية {cycle.target_year}.',
                   f"{reverse('training:my_needs_tasks')}?unit={unit.pk}", category='Action', module='training',
                   action_label='تسجيل الاحتياجات', required_action='إدخال احتياجات الوحدة المفوضة',
                   aggregate_key=f'survey-unit-task-{unit.pk}-{target.pk}',
                   subject_type='NeedsSurveyUnit', subject_id=unit.pk,
                   actor_username=request.user.username)
        messages.success(request, f'تم تفويض {target.display_name} على وحدة {unit.org_unit_name}.')
        return redirect(back)

    def _assign_unit(self, request, cycle):
        """إسناد/تغيير/إزالة مسؤول إدخال الاحتياجات لوحدة — عبر person-picker."""
        back = reverse('training:survey_detail', args=[cycle.pk])
        unit = get_object_or_404(NeedsSurveyUnit, pk=request.POST.get('unit'), cycle=cycle)
        if not _can_manage_unit(request.user, unit):
            raise PermissionDenied('إسناد المسؤول متاح لمسؤول الوحدة أو مراجع الاحتياجات.')
        if not unit_accepts_assignment(unit):
            messages.error(request, 'لا يمكن تغيير المسؤول بعد بدء مراجعة الوحدة أو إغلاق الحصر.')
            return redirect(back)
        file_number = request.POST.get('assignee_file_number', '').strip()
        target = None
        if file_number:
            target = User.objects.filter(employee_file_number=file_number, is_active=True).first()
            if target is None:
                messages.error(request, 'لا يوجد حساب مستخدم نشط بهذا الرقم الوظيفي.')
                return redirect(back)
        old = unit.assignee_username
        old_manager = (unit.manager_file_number, unit.manager_name)
        unit.assignee_username = target.username if target else ''
        update_fields = ['assignee_username']
        if 'manager_file_number' in request.POST:
            # حقل المدير يُرسل مع نموذج الإدارة فقط — غيابه يعني عدم المساس به
            unit.manager_file_number = request.POST.get('manager_file_number', '').strip()[:30]
            unit.manager_name = request.POST.get('manager_name', '').strip()[:160]
            update_fields += ['manager_file_number', 'manager_name']
        changed = (old != unit.assignee_username
                   or (unit.manager_file_number, unit.manager_name) != old_manager)
        if not changed:
            messages.info(request, 'لا يوجد تغيير في بيانات الوحدة.')
            return redirect(back)
        unit.save(update_fields=update_fields)
        previous = User.objects.filter(username=old, is_active=True).first() if old else None
        if previous:
            complete_notifications('NeedsSurveyUnit', unit.pk, users=[previous])
        complete_notifications('NeedsSurveyRequest', unit.request_id, users=[request.user])
        audit(actor=request.user, action='SurveyUnitAssigneeChanged', module='training',
              entity='NeedsSurveyUnit', entity_id=unit.pk,
              details=f'{cycle.code} · {unit.org_unit_name} · مسؤول: {old or "—"} → '
                      f'{unit.assignee_username or "—"} · مدير: '
                      f'{old_manager[0] or "—"} → {unit.manager_file_number or "—"}',
              request=request)
        if unit.manager_file_number and old_manager != (unit.manager_file_number, unit.manager_name):
            manager_user = User.objects.filter(
                employee_file_number=unit.manager_file_number, is_active=True).first()
            if manager_user:
                notify(manager_user, f'تعيين مدير مسؤول عن وحدة: {unit.org_unit_name}',
                       f'أُسندت إليك إدارة وحدة {unit.org_unit_name} ضمن عملية الحصر '
                       f'{cycle.target_year}.',
                       f"{reverse('training:survey_detail', args=[cycle.pk])}?unit={unit.pk}",
                       category='Info', module='training',
                       actor_username=request.user.username)
        if target:
            if (cycle.status == Statuses.OPEN and not unit.no_needs
                    and unit.request.status in REQUEST_EDITABLE_STATUSES):
                notify(target, f'إسناد مسؤولية إدخال احتياجات: {cycle.name}',
                       f'أُسندت إليك مسؤولية إدخال احتياجات وحدة {unit.org_unit_name} '
                       f'ضمن عملية {cycle.target_year}.',
                       f"{reverse('training:my_needs_tasks')}?unit={unit.pk}", category='Action', module='training',
                       action_label='تسجيل الاحتياجات', required_action='إدخال احتياجات الوحدة المسندة',
                       aggregate_key=f'survey-unit-task-{unit.pk}-{target.pk}',
                       subject_type='NeedsSurveyUnit', subject_id=unit.pk,
                       actor_username=request.user.username)
            messages.success(request,
                             f'تم إسناد {target.display_name or target.username} '
                             f'مسؤولًا عن وحدة {unit.org_unit_name}.')
        elif old == unit.assignee_username:
            messages.success(request, f'تم تحديث بيانات مدير الوحدة {unit.org_unit_name}.')
        else:
            if (cycle.status == Statuses.OPEN and not unit.no_needs
                    and unit.request.status in REQUEST_EDITABLE_STATUSES):
                notify_unit_tasks([unit], cycle, request.user)
            messages.success(request, f'تم إزالة مسؤول وحدة {unit.org_unit_name}.')
        return redirect(back)


class SurveyNeedsView(CapabilityRequiredMixin, TableMixin):
    """تفاصيل احتياجات الحصر مع الحفاظ على نطاق الوحدة أو الطلب."""

    any_capabilities = (
        Caps.TRAINING_NEEDS_ENTER, Caps.TRAINING_NEEDS_REVIEW,
        Caps.TRAINING_SUPERVISE, Caps.TRAINING_REPORTS,
    )
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_audit_entity = 'TrainingNeed'
    table_actions_dropdown = True
    table_search_fields = ['code', 'title', 'org_unit_name', 'skill_description']
    table_default_size = 10

    @property
    def table_export_name(self):
        return f'احتياجات-حصر-{self.cycle.code}'

    @property
    def table_export_title(self):
        return f'الاحتياجات المسجلة — {self.cycle.name} ({self.cycle.code})'

    table_columns = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('title', 'الاحتياج', sort_field='title'),
        Column('org_unit_name', 'الوحدة', filter='text', filter_field='org_unit_name',
               sort_field='org_unit_name'),
        Column('priority', 'الأولوية', filter='select', sort_field='priority',
               export=lambda o: o.get_priority_display()),
        Column('target_count', 'المستهدف', filter='none', align='end', sort_field='target_count'),
        Column('status', 'الحالة', filter='select', sort_field='status',
               export=lambda o: o.get_status_display(), tone=lambda o: _status_tone(o.status),
               sub=lambda o: o.review_reason),
        Column('actions', '', filter='none', exportable=False),
    ]

    def dispatch(self, request, *args, **kwargs):
        self.cycle = get_object_or_404(NeedsSurveyCycle, pk=kwargs['pk'])
        self.unit_pk = request.GET.get('unit', '').strip()
        self.request_pk = request.GET.get('request', '').strip()
        self.selected_unit = (self.cycle.units.filter(pk=int(self.unit_pk)).first()
                              if self.unit_pk.isdigit() else None)
        self.selected_request = (self.cycle.requests.filter(pk=int(self.request_pk)).first()
                                 if self.request_pk.isdigit() else None)
        return super().dispatch(request, *args, **kwargs)

    def has_required_capability(self, user):
        if super().has_required_capability(user):
            return True
        return _survey_manager_access(user, self.cycle)

    def get_base_queryset(self):
        queryset = self.cycle.needs.select_related('category', 'proposed_program')
        scope = training_need_scope_q(self.request.user)
        if scope is not None:
            queryset = queryset.filter(scope)
        if self.unit_pk:
            if self.selected_unit is None:
                return queryset.none()
            queryset = queryset.filter(org_unit_code=self.selected_unit.org_unit_code)
        if self.request_pk:
            if self.selected_request is None:
                return queryset.none()
            codes = self.selected_request.units.values_list('org_unit_code', flat=True)
            queryset = queryset.filter(org_unit_code__in=codes)
        return queryset.order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        subject = ''
        back_url = reverse('training:survey_detail', args=[self.cycle.pk])
        if self.selected_unit:
            subject = self.selected_unit.org_unit_name
            back_url += f'?unit={self.selected_unit.pk}'
        elif self.selected_request:
            subject = self.selected_request.title or self.selected_request.code
            back_url += f'?request={self.selected_request.pk}'
        subtitle = f'{self.cycle.name} — {subject}' if subject else self.cycle.name
        self.request.breadcrumb_chain = [
            {'label': 'عمليات حصر الاحتياجات', 'url': reverse('training:needs_surveys')},
            {'label': self.cycle.name, 'url': reverse('training:survey_detail', args=[self.cycle.pk])},
        ]
        if subject:
            self.request.breadcrumb_chain.append({'label': subject, 'url': back_url})
        self.request.breadcrumb_chain.append({'label': 'الاحتياجات المسجلة'})
        scope_params = ({'unit': self.selected_unit.pk} if self.selected_unit
                        else {'request': self.selected_request.pk} if self.selected_request else {})
        context.update(
            cycle=self.cycle, page_title='الاحتياجات المسجلة', page_subtitle=subtitle,
            page_icon='list', back_url=back_url,
            table_extra_params=scope_params,
            table_reset_url=(self.request.path + (f'?{urlencode(scope_params)}' if scope_params else '')),
        )
        return context

    def get_column_options(self, column):
        if column.key in {'priority', 'status'}:
            field = TrainingNeed._meta.get_field(column.key)
            return [{'value': value, 'label': label} for value, label in field.choices]
        return super().get_column_options(column)

    def get_row_url(self, obj):
        return _need_detail_url(obj, self.request.get_full_path())

    def get_row_actions(self, obj):
        return [{'label': 'فتح', 'icon': 'eye', 'url': self.get_row_url(obj)}]


def mark_unit_started(cycle_id, org_unit_code):
    NeedsSurveyUnit.objects.filter(
        cycle_id=cycle_id, org_unit_code=org_unit_code, started_at__isnull=True,
    ).update(started_at=timezone.now())


def notify_need_review(need, actor, action_label, reason=''):
    """إشعار مسؤولي الوحدة بنتيجة مراجعة الاحتياج."""
    unit = NeedsSurveyUnit.objects.filter(
        cycle_id=need.cycle_id, org_unit_code=need.org_unit_code).first()
    if not unit:
        return
    body = f'{need.title} — {reason}' if reason else need.title
    actionable = action_label in {'إرجاع الاحتياج للاستكمال', 'استفسار عن الاحتياج'}
    for user in survey_unit_recipients([unit]):
        if user == actor:
            continue
        notify(user, f'{action_label}: {need.title}', body,
               reverse('training:need_detail', args=[need.pk]),
               category='Action' if actionable else 'Info', module='training',
               action_label='عرض الاحتياج', required_action=body if actionable else '',
               aggregate_key=f'NeedReview:{need.pk}:{action_label}', subject_type='TrainingNeed',
               subject_id=need.pk, actor_username=actor.username)


def apply_need_review(need, actor, action, *, reason='', approved_count='',
                      final_priority='', program_id='', target_count='',
                      category_id='', request=None):
    if not need_action_allowed(need, action):
        return 'هذا الإجراء غير متاح في الحالة الحالية للاحتياج.'
    if action != 'approve' and not reason:
        return 'سبب الإجراء مطلوب.'
    if final_priority and final_priority not in dict(PRIORITY_CHOICES):
        return 'الأولوية النهائية غير معروفة.'

    with transaction.atomic():
        need = TrainingNeed.objects.select_for_update().get(pk=need.pk)
        if not need_action_allowed(need, action):
            return 'هذا الإجراء غير متاح في الحالة الحالية للاحتياج.'
        target = need.target_count
        program = need.proposed_program
        changes = []
        if action == 'approve':
            if not category_id:
                return 'حدد تصنيف الاحتياج قبل الاعتماد.'
            if not program_id:
                return 'حدد البرنامج قبل الاعتماد.'
            if not approved_count:
                return 'حدد العدد المعتمد قبل الاعتماد.'
            if not final_priority:
                return 'حدد الأولوية النهائية قبل الاعتماد.'
            try:
                category_id = str(int(category_id))
                program_id = str(int(program_id))
            except (TypeError, ValueError):
                return 'اختر تصنيفًا وبرنامجًا صحيحين.'
            category = TrainingCategory.objects.filter(pk=category_id).first()
            if category is None:
                return 'التصنيف المحدد غير معروف.'
            effective_category_id = category.pk if category else None
            if target_count:
                if not target_count.isdigit() or int(target_count) < 1:
                    return 'العدد المستهدف المعدّل يجب أن يكون 1 على الأقل.'
                target = int(target_count)
            program = TrainingProgram.objects.filter(
                pk=program_id, status=Statuses.APPROVED).first()
            if program is None:
                return 'اختر برنامجًا معتمدًا.'
            if (effective_category_id and program.category_id
                    and program.category_id != effective_category_id):
                return 'البرنامج لا يتبع تصنيف الاحتياج.'
            if not approved_count.isdigit() or not 1 <= int(approved_count) <= target:
                return 'العدد المعتمد يجب أن يكون بين 1 والعدد المستهدف المعدّل.'
            approved = int(approved_count)
            if target != need.target_count:
                changes.append(f'المستهدف {need.target_count} ← {target}')
            if program_id and program_id != str(need.proposed_program_id):
                changes.append(f'البرنامج ← {program.name}')
            if category_id and category.pk != need.category_id:
                changes.append(f'التصنيف ← {category.name}')

        need.status = NEED_REVIEW_ACTIONS[action][1]
        need.review_reason = reason[:1000]
        need.reviewed_by = actor.username
        need.reviewed_at = timezone.now()
        fields = ['status', 'review_reason', 'reviewed_by', 'reviewed_at']
        if action == 'approve':
            need.review_snapshot = {
                'program_id': need.proposed_program_id, 'target_count': need.target_count,
                'category_id': need.category_id,
            }
            fields.append('review_snapshot')
            need.target_count = target
            need.proposed_program = program
            fields.extend(['target_count', 'proposed_program'])
            if category_id and category.pk != need.category_id:
                need.category = category
                fields.append('category')
            if approved is not None:
                need.approved_count = approved
                fields.append('approved_count')
            if final_priority:
                need.final_priority = final_priority
                fields.append('final_priority')
                changes.append(f'الأولوية ← {need.get_final_priority_display()}')
        if action == 'undo-review':
            need.review_reason = ''
            need.reviewed_by = ''
            need.reviewed_at = None
            need.approved_count = None
            need.final_priority = ''
            fields.extend(['approved_count', 'final_priority'])
            snapshot = need.review_snapshot or {}
            if 'program_id' in snapshot:
                need.proposed_program_id = snapshot['program_id']
                fields.append('proposed_program')
            if 'target_count' in snapshot:
                need.target_count = snapshot['target_count']
                fields.append('target_count')
            if 'category_id' in snapshot:
                need.category_id = snapshot['category_id']
                fields.append('category')
            need.review_snapshot = {}
            fields.append('review_snapshot')
        elif action != 'approve':
            need.approved_count = None
            need.final_priority = ''
            fields.extend(['approved_count', 'final_priority'])
        need.save(update_fields=fields)
        mark_unit_started(need.cycle_id, need.org_unit_code)
        complete_notifications('TrainingNeed', need.pk)
        if action == 'return':
            notify_need_review(need, actor, 'إرجاع الاحتياج للاستكمال', reason)
        elif action == 'undo-review':
            notify_need_review(need, actor, 'التراجع عن مراجعة الاحتياج')
        details = ' · '.join(part for part in ('، '.join(changes), reason) if part)
        audit_actions = {
            'approve': 'NeedApprove',
            'return': 'NeedReturn',
            'exclude': 'NeedExclude',
            'undo-review': 'NeedReviewUndone',
        }
        audit(actor=actor, action=audit_actions[action], module='training',
              entity='TrainingNeed', entity_id=need.pk, details=details, request=request,
              severity='info' if action == 'approve' else 'warning')
    return None


def add_need_to_plan(plan, need):
    item = TrainingPlanItem.objects.create(
        plan=plan, program=need.proposed_program, title=need.title,
        period_from=need.timing_from, period_to=need.timing_to, source_type='Need',
    )
    PlanItemNeed.objects.create(
        plan_item=item, need=need, allocated_count=need.allocation_cap)
    unit = OrgUnit.objects.filter(code=need.org_unit_code, is_active=True).first()
    if unit:
        item.units.add(unit)
    item.jobs.set(need.job_titles.values_list('pk', flat=True))
    need.sync_execution_status()
    mark_unit_started(need.cycle_id, need.org_unit_code)
    return item


def _lookup_items(set_code):
    from core.models import ReferenceItem
    return list(ReferenceItem.objects.filter(set=set_code, is_active=True)
                .order_by('sort_order', 'name'))


NEED_SUBMIT_REQUIRED = {
    'category': 'التصنيف مطلوب عند إرسال الاحتياج.',
    'skill_description': 'وصف المهارة المطلوبة مطلوب عند إرسال الاحتياج.',
}


def add_need_submit_errors(form):
    """يتحقق من الحد الأدنى لإرسال الاحتياج — المسودة تبقى مرنة."""
    for name, message in NEED_SUBMIT_REQUIRED.items():
        value = form.cleaned_data.get(name)
        missing = value is None if name == 'category' else not (value or '').strip()
        if missing:
            form.add_error(name, message)


def need_form_class():
    def extra_clean(form, data):
        cycle = data.get('cycle')
        if cycle and cycle.status != Statuses.OPEN:
            form.add_error('cycle', 'لا يمكن تسجيل احتياج إلا في عملية حصر مفتوحة.')
        target = data.get('target_count')
        if target is not None and target < 1:
            form.add_error('target_count', 'العدد المستهدف يجب أن يكون 1 على الأقل.')
        start, end = data.get('timing_from'), data.get('timing_to')
        if start and end and end < start:
            form.add_error('timing_to', 'نهاية فترة التدريب تسبق بدايتها.')
        category = data.get('category')
        program = data.get('proposed_program')
        if category and program and program.category_id and program.category_id != category.pk:
            form.add_error('proposed_program', 'البرنامج المقترح لا يتبع تصنيف الاحتياج.')

    form_class = build_model_form(TrainingNeed, [
        'cycle', 'title', 'skill_description', 'source',
        'category', 'proposed_program', 'priority', 'target_count',
        'timing_from', 'timing_to',
        'job_titles', 'notes',
    ], extra_clean=extra_clean, widgets={
        'skill_description': {'rows': 3},
        'notes': {'rows': 3},
    })
    base_init = form_class.__init__

    def __init__(self, *args, **kwargs):
        base_init(self, *args, **kwargs)
        self.fields['category'].label = 'تصنيف الاحتياج'
        self.fields['category'].empty_label = '— اختر تصنيفًا —'
        self.fields['category'].submit_required = True
        self.fields['proposed_program'].label = 'البرنامج المقترح'
        self.fields['proposed_program'].empty_label = '— اختر برنامجًا —'
        self.fields['skill_description'].submit_required = True
        self.fields['target_count'].widget.attrs['min'] = 1
        items = _lookup_items('NeedSource')
        if items:
            choices = [(item.code, item.name) for item in items]
            instance = getattr(self, 'instance', None)
            current = getattr(instance, 'source', '') if instance is not None and instance.pk else ''
            if current and current not in dict(choices):
                choices.append((current, current))
            self.fields['source'].choices = choices
        self._scope_program()

    def _scope_program(self):
        """يبقي برامج التصنيف المختار + غير المصنّفة، ويوسم كل خيار بـ
        data-category لتصفية فورية في الواجهة عند تغيير التصنيف."""
        field = self.fields.get('proposed_program')
        if field is None:
            return
        queryset = TrainingProgram.objects.all()
        category_id = selected_category_id(self)
        if category_id:
            queryset = queryset.filter(
                Q(category_id=category_id) | Q(category__isnull=True))
        if self.instance.pk and self.instance.proposed_program_id:
            queryset = queryset | TrainingProgram.objects.filter(
                pk=self.instance.proposed_program_id)
        field.queryset = queryset.distinct().order_by('name')
        widget = CategoryOptionSelect(attrs=dict(field.widget.attrs))
        widget.choices = field.choices
        widget.category_map = {
            str(program.pk): program.category_id for program in field.queryset
        }
        widget.attrs['data-filter-source'] = 'id_category'
        widget.attrs['data-category-strict'] = '1'
        field.widget = widget

    form_class._scope_program = _scope_program
    form_class.__init__ = __init__
    return form_class


def _delegated_pairs(user):
    """أزواج (cycle_id, org_unit_code) فوّض فيها المستخدم إدخال الاحتياجات."""
    if not user or not user.is_authenticated:
        return []
    return list(NeedsSurveyDelegation.objects.filter(username=user.username)
                .values_list('survey_unit__cycle_id', 'survey_unit__org_unit_code'))


def need_delegated(user, need) -> bool:
    return (need.cycle_id, need.org_unit_code) in {
        (cycle_id, code) for cycle_id, code in _delegated_pairs(user)}


def _can_manage_unit(user, unit) -> bool:
    """إدارة الإسناد والتفويض لمدير الوحدة أو مراجع الاحتياجات فقط."""
    if user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
        return True
    if unit.manager_file_number and user.employee_file_number == unit.manager_file_number:
        return True
    if 'UnitManager' in user.role_codes and (
            user.in_org_scope(unit.org_unit_code)
            or user.in_org_scope(unit.request.approver_org_unit_code)):
        return True
    return bool(
        user.employee_file_number
        and OrgUnit.objects.filter(
            code=unit.request.approver_org_unit_code,
            manager_file_number=user.employee_file_number,
        ).exists()
    )


class NeedsListView(CapabilityRequiredMixin, TableMixin):
    """شاشة مراجعة الاحتياجات واعتمادها فرديًا."""

    capability = Caps.TRAINING_NEEDS_REVIEW
    template_name = 'training/needs_center.html'
    context_object_name = 'objects'
    table_export_name = 'الاحتياجات-التدريبية'
    table_export_title = 'الاحتياجات التدريبية'
    table_audit_entity = 'TrainingNeed'
    table_search_fields = ['code', 'title', 'org_unit_name', 'skill_description']
    table_default_size = 25
    table_actions_dropdown = True

    _COLUMNS = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('title', 'الاحتياج', sort_field='title',
               sub=lambda o: ' · '.join(part for part in (o.org_unit_name, o.review_reason) if part)),
        Column('cycle', 'العملية', filter='select', filter_field='cycle_id', cast='int',
               sort_field='cycle__name', export=lambda o: o.cycle.name),
        Column('category', 'التصنيف', filter='select', filter_field='category_id', cast='int',
               sort_field='category__name', export=lambda o: o.category.name if o.category else '—'),
        Column('proposed_program', 'البرنامج المقترح', filter='none',
               sort_field='proposed_program__name',
               export=lambda o: o.proposed_program.name if o.proposed_program else '—'),
        Column('priority', 'الأولوية', filter='select', sort_field='priority',
               export=lambda o: o.get_priority_display()),
        Column('target_count', 'المستهدف', filter='none', align='end', sort_field='target_count',
               sub=lambda need: f'المعتمد {need.approved_count}' if need.approved_count is not None else ''),
        Column('status', 'الحالة', filter='select', sort_field='status',
               export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    @property
    def table_columns(self):
        return [
            Column('order', '', filter='none', exportable=False, align='center'),
            *self._COLUMNS,
        ]

    def _review_tab(self):
        tab = self.request.GET.get('tab', 'pending')
        return tab if tab in REVIEW_TAB_FILTERS else 'pending'

    def get(self, request, *args, **kwargs):
        tab = request.GET.get('tab')
        if tab and tab not in REVIEW_TAB_FILTERS:
            params = request.GET.copy()
            params['tab'] = 'pending'
            return redirect(f"{reverse('training:needs')}?{params.urlencode()}")
        return super().get(request, *args, **kwargs)

    def get_base_queryset(self):
        queryset = TrainingNeed.objects.select_related(
            'cycle', 'category', 'proposed_program').prefetch_related('plan_links')
        queryset = queryset.exclude(status=Statuses.DRAFT).filter(
            REVIEW_TAB_FILTERS[self._review_tab()])
        scope = training_need_scope_q(self.request.user)
        if scope is not None:
            queryset = queryset.filter(scope)
        return queryset.order_by('-review_order', '-created_at', '-pk')

    def get_column_options(self, column):
        if column.key == 'cycle':
            return [{'value': str(pk), 'label': name} for pk, name in
                    NeedsSurveyCycle.objects.order_by('-target_year', 'name').values_list('pk', 'name')]
        if column.key == 'category':
            return [{'value': str(pk), 'label': name} for pk, name in
                    TrainingCategory.objects.order_by('name').values_list('pk', 'name')]
        if column.key in {'priority', 'status'}:
            field = TrainingNeed._meta.get_field(column.key)
            choices = field.choices
            if column.key == 'status':
                review_tab = self._review_tab()
                if review_tab == 'pending':
                    allowed = {Statuses.NEED_PENDING_REVIEW}
                elif review_tab == 'reviewed':
                    allowed = REVIEWED_NEED_STATUSES
                else:
                    allowed = {value for value, _label in choices if value != Statuses.DRAFT}
                choices = [(value, label) for value, label in choices if value in allowed]
            return [{'value': value, 'label': label} for value, label in choices]
        return super().get_column_options(column)

    def _list_url(self):
        params = self.request.GET.copy()
        params.pop('export', None)
        params.pop('from', None)
        query = params.urlencode()
        return reverse('training:needs') + (f'?{query}' if query else '')

    def get_row_url(self, obj):
        return _need_detail_url(obj, self._list_url())

    def get_row_modal(self, obj):
        if obj.status == Statuses.NEED_PENDING_REVIEW:
            return f'review-need-{obj.pk}'
        if need_action_allowed(obj, 'undo-review'):
            return f'undo-need-{obj.pk}'
        return ''

    def get_row_actions(self, obj):
        detail_url = self.get_row_url(obj)
        actions = [{'label': 'عرض', 'icon': 'eye', 'url': detail_url}]
        if obj.status == Statuses.NEED_PENDING_REVIEW:
            actions.append({
                'label': 'مراجعة', 'icon': 'check',
                'modal_open': f'review-need-{obj.pk}',
            })
            return actions
        if need_action_allowed(obj, 'undo-review'):
            actions.append({
                'label': 'تراجع عن المراجعة', 'icon': 'refresh', 'tone': 'warn',
                'modal_open': f'undo-need-{obj.pk}',
            })
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form_needs = [
            need for need in context['object_list']
            if need.status == Statuses.NEED_PENDING_REVIEW
        ]
        if form_needs:
            self._attach_review_programs(form_needs)
        for need in context['object_list']:
            need.review_blocked_by_plan = bool(need.plan_links.exists())
        user = self.request.user
        review_tab = self._review_tab()
        sort_active = any(
            column['key'] == context['sort_key'] and column['sortable']
            for column in context['table_columns']
        )
        reorderable = review_tab == 'pending' and not sort_active
        context.update(
            page_title='مراجعة الاحتياجات التدريبية',
            page_subtitle='مراجعة فردية لكل احتياج معتمد من الجهة',
            page_icon='list',
            review_stats=self._review_stats(user),
            review_tab=review_tab,
            priority_choices=PRIORITY_CHOICES,
            review_categories=TrainingCategory.objects.order_by('name').values('pk', 'name'),
            table_extra_params={'tab': review_tab},
            table_reset_url=reverse('training:needs') + f'?tab={review_tab}',
            table_reorder=reorderable,
            review_order_ids=(','.join(str(row['obj'].pk) for row in context['table_rows'])
                              if reorderable else ''),
        )
        return context

    def _review_stats(self, user):
        return self._scoped_needs(user).exclude(status=Statuses.DRAFT).aggregate(
            total=Count('pk'),
            pending=Count('pk', filter=Q(status=Statuses.NEED_PENDING_REVIEW)),
            reviewed=Count('pk', filter=Q(status__in=REVIEWED_NEED_STATUSES)),
        )

    def _scoped_needs(self, user, **filters):
        queryset = TrainingNeed.objects.filter(**filters).select_related(
            'cycle', 'category', 'proposed_program').prefetch_related('plan_links')
        scope = training_need_scope_q(user)
        if scope is not None:
            queryset = queryset.filter(scope)
        return queryset

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        if action == 'review-one':
            return self._review_one(request)
        if action == 'undo-review-one':
            return self._undo_review_one(request)
        if action == 'reorder':
            return self._reorder_review(request)
        raise PermissionDenied

    @staticmethod
    def _attach_review_programs(needs):
        """خيارات البرنامج لمودال المراجعة: كل البرامج المعتمدة مع تصنيفها —
        قائمة التصنيف في الواجهة تُظهر المطابق فقط."""
        programs = list(TrainingProgram.objects.filter(status=Statuses.APPROVED)
                        .order_by('name').values('pk', 'name', 'category_id'))
        for need in needs:
            need.review_program_options = programs

    def _review_redirect(self, request, clear_sort=False):
        params = request.GET.copy()
        params.pop('export', None)
        params.pop('from', None)
        if clear_sort:
            params.pop('sort', None)
            params.pop('dir', None)
        query = params.urlencode()
        return reverse('training:needs') + (f'?{query}' if query else '')

    def _review_one(self, request):
        back = self._review_redirect(request)
        need_id = request.POST.get('need', '').strip()
        decision = request.POST.get('decision', '').strip()
        if not need_id.isdigit() or decision not in NEED_REVIEW_ACTIONS:
            messages.error(request, 'إجراء المراجعة غير صحيح.')
            return redirect(back)
        with transaction.atomic():
            need = self._scoped_needs(request.user, pk=int(need_id)).select_for_update().first()
            error = apply_need_review(
                need, request.user, decision,
                reason=request.POST.get('reason', '').strip(),
                approved_count=request.POST.get('approved_count', '').strip(),
                final_priority=request.POST.get('final_priority', '').strip(),
                program_id=request.POST.get('program', '').strip(),
                target_count=request.POST.get('target_count', '').strip(),
                category_id=request.POST.get('category', '').strip(),
                request=request,
            ) if need else 'الاحتياج غير متاح ضمن نطاق المراجعة.'
            if error:
                transaction.set_rollback(True)
        if error:
            messages.error(request, error)
            return redirect(back)
        messages.success(request, 'تم تحديث حالة الاحتياج.')
        return redirect(back)

    def _undo_review_one(self, request):
        back = self._review_redirect(request)
        reason = request.POST.get('reason', '').strip()
        if not reason:
            messages.error(request, 'سبب التراجع مطلوب.')
            return redirect(back)
        need_id = request.POST.get('need', '').strip()
        if not need_id.isdigit():
            messages.error(request, 'الاحتياج المحدد غير صحيح.')
            return redirect(back)
        with transaction.atomic():
            need = self._scoped_needs(request.user, pk=int(need_id)).select_for_update().first()
            error = apply_need_review(
                need, request.user, 'undo-review', reason=reason, request=request,
            ) if need else 'الاحتياج غير متاح ضمن نطاق المراجعة.'
            if error:
                transaction.set_rollback(True)
        if error:
            messages.error(request, error)
            return redirect(back)
        messages.success(request, 'تم التراجع عن المراجعة وإعادة الاحتياج إلى قائمة المراجعة.')
        return redirect(back)

    def _reorder_review(self, request):
        if not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
            raise PermissionDenied
        saved, error = self._apply_review_order(request)
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'ok': saved, 'error': error}, status=200 if saved else 400)
        if saved:
            messages.success(request, 'تم حفظ ترتيب المراجعة.')
        else:
            messages.error(request, error)
        return redirect(self._review_redirect(request, clear_sort=True))

    def _apply_review_order(self, request):
        raw_ids = request.POST.get('review_order_ids', '').strip()
        values = raw_ids.split(',') if raw_ids else []
        if not values or len(values) > 100 or any(not value.isdigit() for value in values):
            return False, 'بيانات ترتيب الاحتياجات غير صحيحة.'
        selected_ids = [int(value) for value in values]
        if len(set(selected_ids)) != len(selected_ids):
            return False, 'لا يمكن تكرار الاحتياج في الترتيب.'

        with transaction.atomic():
            ordered = list(self._scoped_needs(
                request.user, status=Statuses.NEED_PENDING_REVIEW,
            ).select_for_update().order_by('-review_order', '-created_at', '-pk'))
            by_id = {need.pk: need for need in ordered}
            if any(pk not in by_id for pk in selected_ids):
                return False, 'بعض الاحتياجات غير متاحة ضمن نطاق المراجعة.'
            old_order = {str(pk): by_id[pk].review_order for pk in selected_ids}
            changed = {}
            for position, need in enumerate(ordered, start=1):
                if need.review_order != position:
                    need.review_order = position
                    changed[need.pk] = need
            positions = sorted((by_id[pk].review_order for pk in selected_ids), reverse=True)
            new_order = {}
            for pk, position in zip(selected_ids, positions, strict=True):
                need = by_id[pk]
                new_order[str(pk)] = position
                if need.review_order != position:
                    need.review_order = position
                    changed[pk] = need
            if changed:
                TrainingNeed.objects.bulk_update(list(changed.values()), ['review_order'], batch_size=100)
                audit(actor=request.user, action='NeedReviewReordered', module='training',
                      entity='TrainingNeed', details=f'{len(selected_ids)} احتياجًا', request=request,
                      old_values={'order': old_order}, new_values={'order': new_order})
        return True, ''



class NeedCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_NEEDS_ENTER
    model = TrainingNeed
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return need_form_class()

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields.pop('cycle', None)
        requested_unit = self.request.GET.get('unit', '').strip()
        self._fixed_unit = None
        if requested_unit:
            if not requested_unit.isdigit():
                raise Http404
            self._fixed_unit = get_object_or_404(
                self._available_units(), pk=int(requested_unit))
            units = [self._fixed_unit]
        else:
            units = self._available_units()
        choices = [(unit.pk, f'{unit.cycle.name} — {unit.org_unit_name}') for unit in units]
        if not self._fixed_unit:
            choices.insert(0, ('', '— اختر الحصر —'))
        form.fields['survey_unit'] = forms.ChoiceField(
            label='الحصر المكلف به', required=True, choices=choices,
            help_text='اختر عملية حصر مفتوحة مسموحًا لوحدتك.',
            widget=forms.Select(attrs={'class': 'select'}),
        )
        if self._fixed_unit:
            form.fields['survey_unit'].initial = self._fixed_unit.pk
        form.order_fields(['survey_unit', *[name for name in form.fields if name != 'survey_unit']])
        return form

    def _available_units(self):
        units = NeedsSurveyUnit.objects.filter(
            cycle__status=Statuses.OPEN,
            request__status__in=REQUEST_EDITABLE_STATUSES,
            no_needs=False,
        ).select_related('cycle', 'request').order_by('-cycle__start_date', 'org_unit_name')
        scope = survey_unit_scope_q(self.request.user)
        return units.filter(scope) if scope is not None else units

    def form_valid(self, form):
        if len(self.request.POST.getlist('survey_unit')) != 1:
            form.add_error('survey_unit', 'اختر عملية حصر واحدة فقط.')
            return self.form_invalid(form)
        user = self.request.user
        unit = self._fixed_unit or get_object_or_404(
            self._available_units(), pk=form.cleaned_data['survey_unit'])
        if not can_enter_need_unit(user, unit.cycle_id, unit.org_unit_code):
            raise PermissionDenied('هذه الوحدة خارج نطاق صلاحيتك.')
        action = self.request.POST.get('action', 'submit')
        if action not in {'save', 'submit'}:
            form.add_error(None, 'إجراء الحفظ غير معروف.')
            return self.form_invalid(form)
        if action == 'submit' and not cycle_accepts_needs(unit.cycle):
            form.add_error('survey_unit', 'لا يمكن إرسال الاحتياج خارج الفترة المفتوحة للحصر.')
            return self.form_invalid(form)
        if action == 'submit':
            add_need_submit_errors(form)
            if form.errors:
                return self.form_invalid(form)
        form.instance.created_by = user
        form.instance.draft_owner_username = user.username
        form.instance.cycle = unit.cycle
        form.instance.org_unit_code = unit.org_unit_code
        form.instance.org_unit_name = unit.org_unit_name
        if action == 'submit':
            form.instance.status = Statuses.NEED_SENT
            form.instance.submitted_by = user.username
            form.instance.submitted_at = timezone.now()
        else:
            form.instance.status = Statuses.DRAFT
        request_submitted = False
        with transaction.atomic():
            response = super().form_valid(form)
            mark_unit_started(form.instance.cycle_id, form.instance.org_unit_code)
            if action == 'submit':
                request_submitted, _ = submit_ready_request(unit.request, user, self.request)
                if not request_submitted:
                    notify_need_manager(form.instance, user)
            audit(actor=user, action='Create', module='training', entity='TrainingNeed',
                  entity_id=self.object.pk, details=self.object.title, request=self.request)
        message = ('تم إرسال الاحتياج لاعتماد الجهة.' if action == 'submit'
                   else 'تم حفظ الاحتياج كمسودة.')
        if request_submitted:
            message += ' وأُرسل طلب الحصر تلقائيًا لاعتماد الجهة.'
        messages.success(self.request, message)
        return response

    def get_success_url(self):
        return_to = safe_redirect_target(self.request, self.request.GET.get('from'), '')
        return _need_detail_url(self.object, return_to)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        fixed_unit = getattr(self, '_fixed_unit', None)
        return_to = safe_redirect_target(
            self.request, self.request.GET.get('from'),
            reverse('training:my_needs_tasks'))
        if fixed_unit:
            unit_url = reverse('training:survey_detail', args=[fixed_unit.cycle_id]) + f'?unit={fixed_unit.pk}'
            chain = _need_source_breadcrumbs(unit_url, fixed_unit.cycle)
            chain.append({'label': fixed_unit.org_unit_name, 'url': unit_url})
        else:
            chain = _need_source_breadcrumbs(return_to)
        chain.append({'label': 'احتياج تدريبي جديد'})
        self.request.breadcrumb_chain = chain
        context.update(
            page_title='احتياج تدريبي جديد',
            page_subtitle=(f'{fixed_unit.cycle.name} — {fixed_unit.org_unit_name}'
                           if fixed_unit else 'تسجيل احتياج وحدة تنظيمية'),
            page_icon='list',
            back_url=return_to,
            need_form=True,
            need_save_label='حفظ كمسودة',
            need_submit_label='حفظ وإرسال لاعتماد الجهة',
            locked_names=['survey_unit'] if fixed_unit else [],
        )
        return context


class NeedUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_NEEDS_ENTER
    model = TrainingNeed
    template_name = 'training/model_form.html'
    context_object_name = 'object'

    def get_form_class(self):
        return need_form_class()

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields.pop('cycle', None)
        return form

    def get_queryset(self):
        unit_match = Q(cycle__units__org_unit_code=F('org_unit_code'))
        queryset = TrainingNeed.objects.filter(
            status__in=NEED_EDITABLE_STATUSES, cycle__status=Statuses.OPEN,
        ).filter(
            unit_match, cycle__units__no_needs=False,
        ).filter(
            Q(cycle__units__request__status__in=REQUEST_EDITABLE_STATUSES)
            | Q(cycle__units__request__status='Approved')
        )
        scope = training_need_scope_q(self.request.user)
        queryset = queryset.filter(scope) if scope is not None else queryset
        return queryset.distinct()

    def form_valid(self, form):
        action = self.request.POST.get('action', 'save')
        if action not in {'save', 'submit'}:
            form.add_error(None, 'إجراء الحفظ غير معروف.')
            return self.form_invalid(form)
        resent = action == 'submit'
        if resent:
            add_need_submit_errors(form)
            if form.errors:
                return self.form_invalid(form)
        manager_approved = False
        survey_unit = None
        if resent:
            if not cycle_accepts_needs(form.instance.cycle):
                form.add_error(None, 'لا يمكن إعادة الإرسال خارج الفترة المفتوحة للحصر.')
                return self.form_invalid(form)
            survey_unit = NeedsSurveyUnit.objects.select_related('request').filter(
                cycle=form.instance.cycle, org_unit_code=form.instance.org_unit_code).first()
            manager_approved = bool(survey_unit and survey_unit.request.status == 'Approved')
            form.instance.status = (Statuses.NEED_PENDING_REVIEW if manager_approved
                                    else Statuses.NEED_SENT)
            form.instance.submitted_by = self.request.user.username
            form.instance.submitted_at = timezone.now()
            form.instance.review_reason = ''
            form.instance.reviewed_by = ''
            form.instance.reviewed_at = None
            form.instance.approved_count = None
            form.instance.final_priority = ''
            form.instance.review_snapshot = {}
        request_submitted = False
        with transaction.atomic():
            response = super().form_valid(form)
            if resent:
                complete_notifications('TrainingNeed', self.object.pk)
                if manager_approved:
                    notify_training_review(self.object, self.request.user)
                else:
                    request_submitted, _ = submit_ready_request(
                        survey_unit.request, self.request.user, self.request)
                    if not request_submitted:
                        notify_need_manager(self.object, self.request.user)
            mark_unit_started(form.instance.cycle_id, form.instance.org_unit_code)
            audit(actor=self.request.user, action='Update', module='training', entity='TrainingNeed',
                  entity_id=self.object.pk, details=self.object.title, request=self.request)
        if resent:
            message = ('تم تحديث الاحتياج وإعادته لمراجعة التدريب.' if manager_approved
                       else 'تم تحديث الاحتياج وإرساله لاعتماد الجهة.')
            if request_submitted:
                message += ' وأُرسل طلب الحصر تلقائيًا لاعتماد الجهة.'
        else:
            message = 'تم حفظ تعديلات الاحتياج.'
        messages.success(self.request, message)
        return response

    def get_success_url(self):
        return_to = safe_redirect_target(self.request, self.request.GET.get('from'), '')
        return _need_detail_url(self.object, return_to)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return_to = safe_redirect_target(self.request, self.request.GET.get('from'), '')
        chain = _need_source_breadcrumbs(return_to, self.object.cycle)
        chain.extend([
            {'label': self.object.title, 'url': reverse('training:need_detail', args=[self.object.pk])},
            {'label': 'تعديل الاحتياج'},
        ])
        self.request.breadcrumb_chain = chain
        context.update(page_title='تعديل الاحتياج', page_subtitle=str(self.object), page_icon='list',
                       back_url=_need_detail_url(self.object, return_to),
                       need_form=True,
                       need_save_label=('حفظ كمسودة' if self.object.status == Statuses.DRAFT
                                        else 'حفظ التعديلات'),
                       need_submit_label='حفظ وإرسال للمراجعة')
        return context


class NeedDetailView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/need_detail.html'

    def get_need(self):
        need = get_object_or_404(
            TrainingNeed.objects.select_related('cycle', 'category', 'proposed_program')
            .prefetch_related('job_titles', 'employees', 'plan_links__plan_item__plan'),
            pk=self.kwargs['pk'],
        )
        if not (need_in_scope(self.request.user, need)
                or need_delegated(self.request.user, need)):
            raise PermissionDenied('هذا الاحتياج خارج نطاق صلاحيتك التنظيمية.')
        return need

    def get_context_data(self, **kwargs):
        need = self.get_need()
        context = super().get_context_data(**kwargs)
        user = self.request.user
        can_review = user.has_cap(Caps.TRAINING_NEEDS_REVIEW)
        can_edit = (user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                    and need.status in NEED_EDITABLE_STATUSES
                    and need.cycle.status == Statuses.OPEN
                    and need_unit_accepts_edits(need))
        can_plan = (user.has_cap(Caps.TRAINING_PLANS) and need.status == Statuses.APPROVED
                    and not need.plan_links.exists())
        default_back = (reverse('training:needs') if can_review
                        else reverse('training:my_needs_tasks'))
        return_to = safe_redirect_target(
            self.request, self.request.GET.get('from'), default_back)
        from_plans = return_to.startswith(reverse('training:plans'))
        from_tasks = return_to.startswith(reverse('training:my_needs_tasks'))
        from_review = return_to.startswith(reverse('training:needs'))
        self.request.breadcrumb_chain = [
            *_need_source_breadcrumbs(return_to, need.cycle),
            {'label': need.title},
        ]
        all_programs = list(
            TrainingProgram.objects.filter(status=Statuses.APPROVED)
            .order_by('name').values('pk', 'name', 'category_id'))
        review_actions = [action for action in NEED_REVIEW_ACTIONS
                          if can_review and need_action_allowed(need, action)]
        context.update(
            need=need,
            page_title=need.title,
            page_subtitle=f'{need.code} · {need.org_unit_name} · {need.get_status_display()}',
            page_icon='list',
            back_url=return_to,
            back_label=(
                'العودة إلى الخطط' if from_plans
                else 'العودة إلى المراجعة' if from_review
                else 'العودة إلى مهام الحصر' if from_tasks
                else 'العودة إلى الاحتياجات'
            ),
            hide_breadcrumb_back=True,
            edit_url=(reverse('training:need_edit', args=[need.pk])
                      + f'?{urlencode({"from": return_to})}'),
            can_edit=can_edit,
            can_resubmit=(can_edit and cycle_accepts_needs(need.cycle)
                          and (need.draft_owner_username in {'', user.username} or can_review)),
            can_delete=(user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                        and need.status == Statuses.DRAFT
                        and need.cycle.status == Statuses.OPEN
                        and need_unit_accepts_edits(need)
                        and (need.draft_owner_username in {'', user.username} or can_review)),
            can_plan=can_plan,
            priority_choices=PRIORITY_CHOICES,
            review_actions=review_actions,
            review_decisions=[action for action in ('approve', 'return', 'exclude')
                              if action in review_actions],
            review_programs=all_programs,
            review_categories=TrainingCategory.objects.order_by('name').values('pk', 'name'),
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        need = get_object_or_404(TrainingNeed.objects.select_for_update(), pk=pk)
        if not (need_in_scope(request.user, need)
                or need_delegated(request.user, need)):
            raise PermissionDenied('هذا الاحتياج خارج نطاق صلاحيتك التنظيمية.')
        # نموذج المراجعة الموحّد يرسل action="review" + decision=القرار —
        # نقرأ القرار أولًا حتى لا يحجب action الوهمي قيمته.
        action = (request.POST.get('decision', '').strip()
                  or request.POST.get('action', '').strip())
        reason = request.POST.get('reason', '').strip()
        return_to = safe_redirect_target(request, request.GET.get('from'), '')
        back = _need_detail_url(need, return_to)
        if action in NEED_REVIEW_ACTIONS:
            if not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW):
                raise PermissionDenied
            error = apply_need_review(
                need, request.user, action, reason=reason,
                approved_count=request.POST.get('approved_count', '').strip(),
                final_priority=request.POST.get('final_priority', '').strip(),
                program_id=request.POST.get('program', '').strip(),
                target_count=request.POST.get('target_count', '').strip(),
                category_id=request.POST.get('category', '').strip(), request=request,
            )
            if error:
                messages.error(request, error)
                return redirect(back)
            messages.success(request, 'تم تحديث حالة الاحتياج.')
            return redirect(back)
        elif action == 'resubmit':
            if (not request.user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                    or need.status not in NEED_EDITABLE_STATUSES
                    or need.cycle.status != Statuses.OPEN
                    or not need_unit_accepts_edits(need)):
                messages.error(request, 'لا يمكن إعادة إرسال هذا الاحتياج.')
                return redirect(back)
            if (need.draft_owner_username not in {'', request.user.username}
                    and not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW)):
                raise PermissionDenied('لا يمكن إرسال مسودة مستخدم آخر.')
            missing = [message for field, message in NEED_SUBMIT_REQUIRED.items()
                       if not getattr(need, field)]
            if missing:
                messages.error(request, ' '.join(missing))
                return redirect(back)
            if not cycle_accepts_needs(need.cycle):
                messages.error(request, 'لا يمكن إعادة الإرسال خارج الفترة المفتوحة للحصر.')
                return redirect(back)
            survey_unit = NeedsSurveyUnit.objects.select_related('request').filter(
                cycle=need.cycle, org_unit_code=need.org_unit_code).first()
            manager_approved = bool(survey_unit and survey_unit.request.status == 'Approved')
            need.status = (Statuses.NEED_PENDING_REVIEW if manager_approved
                           else Statuses.NEED_SENT)
            need.submitted_by = request.user.username
            need.submitted_at = timezone.now()
            need.review_reason = ''
            need.reviewed_by = ''
            need.reviewed_at = None
            need.approved_count = None
            need.final_priority = ''
            need.review_snapshot = {}
            request_submitted = False
            with transaction.atomic():
                need.save(update_fields=[
                    'status', 'submitted_by', 'submitted_at', 'review_reason', 'reviewed_by',
                    'reviewed_at', 'approved_count', 'final_priority', 'review_snapshot',
                ])
                mark_unit_started(need.cycle_id, need.org_unit_code)
                complete_notifications('TrainingNeed', need.pk)
                if manager_approved:
                    notify_training_review(need, request.user)
                else:
                    request_submitted, _ = submit_ready_request(
                        survey_unit.request, request.user, request)
                    if not request_submitted:
                        notify_need_manager(need, request.user)
                audit(actor=request.user, action='NeedResubmitted', module='training', entity='TrainingNeed',
                      entity_id=need.pk, details=need.title, request=request)
            message = ('أُعيد إرسال الاحتياج لمراجعة التدريب.' if manager_approved
                       else 'أُعيد إرسال الاحتياج لاعتماد الجهة.')
            if request_submitted:
                message += ' وأُرسل طلب الحصر تلقائيًا لاعتماد الجهة.'
            messages.success(request, message)
            return redirect(back)
        elif action == 'convert':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if need.status != Statuses.APPROVED or need.plan_links.exists():
                messages.error(request, 'لا يمكن إضافة الاحتياج إلى خطة في حالته الحالية.')
                return redirect(back)
            if need_data_missing(need):
                messages.error(request, 'حدد تصنيف الاحتياج وبرنامجه قبل إضافته إلى خطة.')
                return redirect(back)
            program = need.proposed_program
            if (program.status != Statuses.APPROVED
                    or (program.category_id and program.category_id != need.category_id)):
                messages.error(request, 'راجع اعتماد البرنامج وتوافقه مع تصنيف الاحتياج قبل إنشاء الخطة.')
                return redirect(back)
            if not need.allocation_cap or not OrgUnit.objects.filter(code=need.org_unit_code, is_active=True).exists():
                messages.error(request, 'راجع العدد المعتمد وتفعيل الوحدة المستهدفة قبل إنشاء الخطة.')
                return redirect(back)
            year = need.cycle.target_year
            start = need.timing_from or date(year, 1, 1)
            end = need.timing_to or date(year, 12, 31)
            if end < start:
                messages.error(request, 'راجع فترة التدريب المطلوبة قبل إنشاء الخطة.')
                return redirect(back)
            with transaction.atomic():
                plan = TrainingPlan.objects.create(
                    name=f'خطة {year} — {need.title}'[:200], year=year,
                    start_date=start, end_date=end,
                    created_by=request.user, status=Statuses.DRAFT,
                )
                add_need_to_plan(plan, need)
                audit(actor=request.user, action='NeedAddedToPlan', module='training', entity='TrainingNeed',
                      entity_id=need.pk, details=f'إضافة إلى مسودة الخطة {plan.code}', request=request)
            messages.success(request, f'تمت إضافة الاحتياج إلى مسودة الخطة {plan.code}.')
            return redirect('training:plan_detail', pk=plan.pk)
        elif action == 'delete':
            if (not request.user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                    or need.status != Statuses.DRAFT or need.cycle.status != Statuses.OPEN
                    or not need_unit_accepts_edits(need)
                    or (need.draft_owner_username not in {'', request.user.username}
                        and not request.user.has_cap(Caps.TRAINING_NEEDS_REVIEW))):
                messages.error(request, 'لا يمكن حذف هذا الاحتياج.')
                return redirect(back)
            title = need.title
            survey_unit = NeedsSurveyUnit.objects.select_related('request').filter(
                cycle=need.cycle, org_unit_code=need.org_unit_code).first()
            request_submitted = False
            with transaction.atomic():
                need.delete()
                audit(actor=request.user, action='Delete', module='training', entity='TrainingNeed',
                      entity_id=pk, details=title, request=request, severity='warning')
                if survey_unit:
                    request_submitted, _ = submit_ready_request(
                        survey_unit.request, request.user, request)
            message = 'تم حذف مسودة الاحتياج.'
            if request_submitted:
                message += ' وأُرسل طلب الحصر تلقائيًا لاعتماد الجهة.'
            messages.success(request, message)
            return redirect('training:needs')
        else:
            messages.error(request, 'إجراء غير معروف.')
            return redirect(back)


class MyNeedsTasksView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/my_needs_tasks.html'

    def get_context_data(self, **kwargs):
        user = self.request.user
        self.request.breadcrumb_chain = [
            {'label': 'عمليات حصر الاحتياجات', 'url': reverse('training:needs_surveys')},
            {'label': 'مهام حصر الاحتياجات'},
        ]
        units = NeedsSurveyUnit.objects.filter(cycle__status=Statuses.OPEN)
        scope = survey_unit_scope_q(user)
        if scope is not None:
            units = units.filter(scope)
        selected_unit = self.request.GET.get('unit', '').strip()
        if selected_unit.isdigit():
            units = units.filter(pk=int(selected_unit))
        units = list(annotate_unit_needs(
            units.select_related('cycle', 'request')
            .prefetch_related('delegations', 'request__units__delegations')
            .order_by('-cycle__start_date')))
        needs_counts = {}
        for cycle_id, code, total in (
            TrainingNeed.objects.filter(cycle_id__in={u.cycle_id for u in units})
            .order_by().values('cycle_id', 'org_unit_code')
            .annotate(total=Count('pk')).values_list('cycle_id', 'org_unit_code', 'total')
        ):
            needs_counts.setdefault(cycle_id, {})[code] = total
        for unit in units:
            unit.request.display_status = request_display_status(
                unit.request, needs_counts=needs_counts.get(unit.cycle_id, {}))
            unit.can_enter = (user.has_cap(Caps.TRAINING_NEEDS_ENTER)
                              and can_enter_need_unit(user, unit.cycle_id, unit.org_unit_code))
            accepting = unit.can_enter and cycle_accepts_needs(unit.cycle)
            editable = unit.request.status in REQUEST_EDITABLE_STATUSES
            unit.can_add_need = accepting and editable and not unit.no_needs
            unit.can_no_needs = (accepting and editable and not unit.no_needs
                                 and unit.needs_count == 0)
            unit.can_reopen = (accepting and editable and unit.no_needs
                               and unit.needs_count == 0)
            # للتقدم المرئي: عدد الاحتياجات الجاهزة (غير المحجوبة)
            unit.ready_needs_count = max(0, unit.needs_count - unit.blocked_needs_count)
        units_complete_count = sum(
            1 for u in units
            if u.no_needs or (u.needs_count > 0 and u.blocked_needs_count == 0)
        )
        units_pending_count = len(units) - units_complete_count
        my_needs = TrainingNeed.objects.all()
        need_scope = training_need_scope_q(user)
        if need_scope is not None:
            my_needs = my_needs.filter(need_scope)
        if selected_unit.isdigit() and units:
            unit = units[0]
            my_needs = my_needs.filter(cycle_id=unit.cycle_id, org_unit_code=unit.org_unit_code)
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='مهام حصر الاحتياجات',
            page_subtitle='عمليات الحصر المفتوحة المكلف بها وحدتك أو المفوَّضة إليك',
            page_icon='clipboard', units=units,
            my_needs=my_needs.order_by('-created_at')[:20],
            units_complete_count=units_complete_count,
            units_pending_count=units_pending_count,
        )
        return context


class NeedsLookupsView(CapabilityRequiredMixin, TemplateView):
    """قائمة مصادر الاحتياج المستخدمة في نموذج التسجيل."""

    capability = Caps.ADMIN
    template_name = 'training/needs_lookups.html'
    set_code = 'NeedSource'
    set_label = 'مصادر الاحتياج'

    def get_context_data(self, **kwargs):
        from core.models import ReferenceItem

        context = super().get_context_data(**kwargs)
        edit_id = self.request.GET.get('edit', '')
        context.update(
            page_title='قوائم قيم الاحتياجات',
            page_subtitle='تعريف مصادر الاحتياج التي تظهر عند تسجيل الاحتياجات — إدارة للنظام فقط',
            page_icon='filter',
            set_code=self.set_code,
            set_label=self.set_label,
            items=ReferenceItem.objects.filter(set=self.set_code).order_by('sort_order', 'name'),
            edit_item=ReferenceItem.objects.filter(pk=edit_id, set=self.set_code).first() if edit_id.isdigit() else None,
        )
        return context

    def post(self, request):
        from core.models import ReferenceItem

        action = request.POST.get('action', 'save')
        if action == 'delete':
            item = get_object_or_404(ReferenceItem, pk=request.POST.get('id'), set=self.set_code)
            audit(actor=request.user, action='NeedsLookupDeleted', module='training',
                  entity='ReferenceItem', entity_id=item.pk, details=item.name, request=request)
            item.delete()
            messages.success(request, 'تم حذف البند من القائمة.')
        else:
            item_id = request.POST.get('id', '')
            name = request.POST.get('name', '').strip()
            code = request.POST.get('code', '').strip()
            sort_order = request.POST.get('sort_order', '').strip() or '0'
            if not name:
                messages.error(request, 'اسم العنصر مطلوب.')
                return redirect(reverse('training:needs_lookups'))
            if item_id.isdigit():
                item = get_object_or_404(ReferenceItem, pk=item_id, set=self.set_code)
                item.name = name
                item.sort_order = int(sort_order) if sort_order.isdigit() else item.sort_order
                item.save(update_fields=['name', 'sort_order'])
            else:
                if not code:
                    seq = ReferenceItem.objects.filter(set=self.set_code).count() + 1
                    while ReferenceItem.objects.filter(set=self.set_code, code=f'NS{seq:03d}').exists():
                        seq += 1
                    code = f'NS{seq:03d}'
                item, _ = ReferenceItem.objects.update_or_create(
                    set=self.set_code, code=code,
                    defaults={'name': name, 'sort_order': int(sort_order) if sort_order.isdigit() else 0},
                )
            audit(actor=request.user, action='NeedsLookupSaved', module='training',
                  entity='ReferenceItem', entity_id=item.pk, details=item.name, request=request)
            messages.success(request, 'تم حفظ البند في القائمة.')
        return redirect(reverse('training:needs_lookups'))

