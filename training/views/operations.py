import json
from uuid import uuid4
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from typing import ClassVar
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, Exists, F, Max, OuterRef, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.models import User
from accounts.permissions import CapabilityRequiredMixin, Caps
from core.modals import is_modal_request, modal_done
from core.pdf import pdf_date, pdf_response, pdf_time, user_display_name
from core.services import audit, notify, safe_redirect_target
from core.table import Column, TableMixin, export_csv_sections, export_xlsx_sections

from ..access import (can_print_certificate, event_in_scope, results_entry_allowed,
                      scope_codes, scoped_events)
from ..forms import build_model_form
from ..models import (
    ATTENDANCE_STATUS_CHOICES,
    AssessmentScore,
    AssessmentTest,
    AttendanceRecord,
    AttendanceSheet,
    Certificate,
    Coordinator,
    EventDay,
    EventEvaluationLink,
    EventGroup,
    EventSession,
    EvaluationPaperForm,
    GroupCompletionReport,
    GroupCoordinator,
    GroupIssue,
    GroupReadiness,
    GroupTrainer,
    Nomination,
    SapTransferLog,
    Statuses,
    TrainingEvent,
    TrainingResult,
)
from .masters import ModalFormMixin

LOCKED_EVENT_STATUSES = frozenset({
    Statuses.PENDING_RESULTS, Statuses.COMPLETED, Statuses.CLOSED, Statuses.CANCELLED,
})


def employee_search(request, queryset):
    term = request.GET.get('search', '').strip()
    if term:
        match = Q(employee_name__icontains=term) | Q(employee_file_number__icontains=term)
        if queryset.model == Certificate:
            match |= Q(code__icontains=term)
        else:
            match |= Q(group__name__icontains=term)
        queryset = queryset.filter(match)
    return queryset


def employee_page(request, queryset):
    return Paginator(employee_search(request, queryset), 50).get_page(request.GET.get('page'))


def active_results(queryset=None):
    """النتائج السارية فقط: مجموعات غير ملغاة ولا ترشيح غير مؤكد لصاحبها."""
    queryset = queryset if queryset is not None else TrainingResult.objects.all()
    stale = Nomination.objects.filter(
        event_id=OuterRef('event_id'),
        employee_file_number=OuterRef('employee_file_number'),
    ).exclude(status='Confirmed')
    return queryset.exclude(group__status=Statuses.CANCELLED).filter(
        Q(nomination__isnull=True) | Q(nomination__status='Confirmed'),
    ).exclude(Exists(stale))


def purge_nomination_outcomes(nomination):
    """إزالة آثار ترشيح ملغى/معتذر: النتيجة (وشهادتها) وسجلات الحضور والدرجات."""
    group = nomination.group
    TrainingResult.objects.filter(
        group=group, employee_file_number=nomination.employee_file_number,
    ).filter(approved=False, certificate__isnull=True, sap_logs__isnull=True).delete()
    AttendanceRecord.objects.filter(
        sheet__group=group, employee_file_number=nomination.employee_file_number,
    ).delete()
    AssessmentScore.objects.filter(
        test__group=group, employee_file_number=nomination.employee_file_number,
    ).delete()


def approve_event_results(event, actor, *, reason='', from_status=None, record_state=True):
    """اعتماد نتائج الحدث والإشعارات والمجموعات، واختياريًا
    إكمال الحدث وتسجيل انتقال الحالة وتحديث بند الخطة."""
    results = list(active_results(
        event.results.filter(approved=False),
    ).exclude(status='PendingReview').select_related('group', 'event', 'event__program'))
    approve_result_records(results, actor)
    for result in results:
        employee_user = User.objects.filter(
            employee_file_number=result.employee_file_number).first()
        if employee_user:
            notify(employee_user, f'نتيجة تدريب: {event.program.name}',
                   f'{event.code} · {result.get_status_display()} · نسبة الحضور {result.attendance_percent}%',
                   reverse('training:my_results'), category='Info', module='training',
                   subject_type='TrainingResult', subject_id=result.pk,
                   template_code='RESULT_APPROVED',
                   context={'program_name': event.program.name,
                            'status': result.get_status_display(),
                            'attendance': result.attendance_percent})
    event.groups.exclude(status=Statuses.CANCELLED).update(status=Statuses.COMPLETED)
    if record_state:
        from .events import _record_event_state, _sync_plan_item_needs
        previous = from_status if from_status is not None else event.status
        event.status = Statuses.COMPLETED
        event.save(update_fields=['status'])
        _record_event_state(event, actor.username, reason=reason, from_status=previous)
        if event.plan_item_id:
            from ..models import TrainingPlanItem
            item = TrainingPlanItem.objects.select_related('plan').get(pk=event.plan_item_id)
            TrainingPlanItem.refresh_many([item], persist=True)
        _sync_plan_item_needs(event.plan_item_id)
    return results


def _event_results_gap(event):
    """فجوة نتائج الحدث: المجموعات غير الملغاة، المرشحون المؤكدون بلا نتيجة،
    وعدد النتائج قيد المراجعة."""
    group_ids = list(event.groups.exclude(
        status=Statuses.CANCELLED).values_list('pk', flat=True))
    confirmed = Nomination.objects.filter(
        event=event, group_id__in=group_ids, status='Confirmed',
    ).values_list('group_id', 'employee_file_number', 'employee_name', 'group__name')
    active = active_results(TrainingResult.objects.filter(
        event=event, group_id__in=group_ids))
    results = set(active.values_list('group_id', 'employee_file_number'))
    missing = [
        {'employee_name': name, 'group_name': gname}
        for gid, fname, name, gname in confirmed
        if (gid, fname) not in results
    ]
    pending = active.filter(status='PendingReview').count()
    return group_ids, missing, pending


def event_results_error(event):
    group_ids, missing, pending = _event_results_gap(event)
    if not group_ids:
        return 'لا توجد مجموعات غير ملغاة لإرسال نتائجها.'
    if missing:
        return f'احتسب نتائج جميع المرشحين المؤكدين أولًا؛ المتبقي {len(missing)}.'
    if pending:
        return f'توجد {pending} نتيجة قيد المراجعة؛ احتسبها قبل الإرسال.'
    if event.status == Statuses.IN_PROGRESS and event.groups.exclude(
            status=Statuses.CANCELLED).exclude(nominations__status='Confirmed').exists():
        return 'توجد مجموعة بلا مرشحين مؤكدين. استكمل الترشيحات أو ألغِ المجموعة الفارغة.'
    return ''


def event_missing_results(event):
    """المرشحون المؤكدون الذين لم تُحتسب نتائجهم — لعرض أسمائهم في تنبيه المانع."""
    return _event_results_gap(event)[1]


def result_certificate_type(result, program):
    if result.status == 'Passed':
        return 'Pass'
    if result.status in {'Absent', 'PendingReview'}:
        return None
    if not result.attendance_percent or result.attendance_percent < program.attendance_threshold:
        return None
    return 'Attendance'


def approve_result_records(results, actor):
    approved = list(results)
    if any(result.status == 'PendingReview' for result in approved):
        raise ValueError('لا يمكن اعتماد نتيجة ما زالت قيد المراجعة.')

    issued_types = dict(Certificate.objects.filter(
        result__in=approved, revoked=False).values_list('result_id', 'type'))
    for result in approved:
        event = result.event
        program = event.program
        result.approved = True
        result.approved_by = actor.username
        result.approved_at = timezone.now()
        result.save(update_fields=['approved', 'approved_by', 'approved_at'])

        # Eligibility alone does not mean a certificate has been issued.
        certificate_type = issued_types.get(result.pk)
        payload = {
            'employee': result.employee_file_number, 'event': event.code,
            'program': program.name, 'from': event.start_date.isoformat(),
            'to': event.end_date.isoformat(), 'hours': str(required_hours(result.group)),
            'attendance': str(result.attendance_percent), 'score': str(result.final_score),
            'status': result.status, 'certificate': certificate_type or '',
        }
        log, created = SapTransferLog.objects.get_or_create(
            source='Result', source_id=result.pk,
            defaults={'result': result, 'employee_file_number': result.employee_file_number,
                      'program_name': program.name, 'status': 'Pending', 'payload': payload},
        )
        if not created and log.status == 'Skipped' and log.error == 'سُحب اعتماد النتائج':
            log.status = 'Pending'
            log.error = ''
            log.processed_at = None
            log.payload = payload
            log.save(update_fields=['status', 'error', 'processed_at', 'payload'])
    return approved


def day_training_hours(day):
    """ساعات التدريب ليوم: المنفذة بأوقاتها الفعلية، والمتبقية بأوقاتها المخططة،
    مع استبعاد الجلسات غير المنفذة أو المعاد جدولتها."""
    if day is None:
        return Decimal('0')
    return sum(
        (session.actual_hours if session.execution_status == 'Executed' else session.hours
         for session in day.sessions.all()
         if session.counts_as_training
         and session.execution_status not in {'NotExecuted', 'Rescheduled'}),
        Decimal('0'),
    )


def scheduled_hours(group):
    """إجمالي الساعات المجدولة/المنفذة للمجموعة — صفر يعني عدم وجود جلسات محتسبة."""
    return sum((day_training_hours(day) for day in group.days.prefetch_related('sessions')),
               Decimal('0'))


def required_hours(group):
    """الساعات المطلوبة لنسبة الحضور — من الجلسات المحتسبة فعلًا فقط."""
    total = scheduled_hours(group)
    if total > 0:
        return total.quantize(Decimal('0.1'))
    return Decimal(str(group.event.program.suggested_hours or 0)) or Decimal(1)


def certificate_hours(group):
    """مدة البرنامج بكل أيامه. الجدول بديل فقط عند غياب إجمالي البرنامج."""
    return Decimal(group.event.program.suggested_hours or 0) or scheduled_hours(group)


def certificate_defaults(result, group, hours):
    """تثبيت مدة الدورة وقت الإصدار أو إعادة الإصدار."""
    event = group.event
    program = event.program
    code = f'CERT-{event.code}-{result.employee_file_number}'
    return {
        'event': event, 'group': group,
        'employee_file_number': result.employee_file_number,
        'employee_name': result.employee_name,
        'program_name': program.name, 'event_code': event.code,
        'group_name': group.name, 'from_date': group.start_date,
        'to_date': group.end_date, 'hours': hours,
        'type': result_certificate_type(result, program),
        'code': code,
        'qr_payload': f'/training/certificates/verify/?code={code}',
    }


def assessment_locked_for_group(group):
    """قفل الاختبارات يشمل المجموعة الملغاة أو الحدث في مرحلة نهائية/النتائج."""
    return group.status == Statuses.CANCELLED or group.event.status in LOCKED_EVENT_STATUSES


def assessment_locked(test):
    """الاختبارات والدرجات مقفلة بعد دخول الحدث مرحلة النتائج أو الاعتماد أو الإغلاق،
    أو عند إلغاء مجموعة الاختبار."""
    return assessment_locked_for_group(test.group)


def group_ops_locked(group, event=None):
    """إجراءات تشغيل المجموعة مقفلة للمجموعة الملغاة أو الحدث في مرحلة نهائية."""
    return group.status == Statuses.CANCELLED or (event or group.event).status in LOCKED_EVENT_STATUSES


def compute_result_outcome(result, program, attendance, tests, scores):
    """تُحسب النتيجة من أفضل المحاولات المسموحة والحضور المسجل."""
    attendance_required = program.pass_method in {'Attendance', 'AttendanceAndExam'}
    score_required = program.pass_method in {'Exam', 'Practical', 'AttendanceAndExam'}
    total_weight = sum((test.weight for test in tests), Decimal(0))
    weighted = Decimal(0)
    incomplete = not tests or total_weight <= 0
    for test in tests:
        score = scores.get((test.pk, result.employee_file_number))
        if score is None or test.max_score <= 0 or test.weight <= 0:
            incomplete = True
        else:
            weighted += score * test.weight / test.max_score
    result.final_score = ((weighted * 100 / total_weight).quantize(Decimal('0.01'))
                          if total_weight > 0 else Decimal(0))
    result.attendance_percent = attendance or Decimal(0)
    result.status = 'PendingReview'
    if not (attendance_required or score_required):
        result.fail_reason = 'راجع طريقة الاجتياز في البرنامج'
    elif attendance_required and attendance is None:
        result.fail_reason = 'لم يُسجّل الحضور بعد'
    elif attendance_required and attendance == 0:
        result.status, result.fail_reason = 'Absent', 'تخلف عن الحضور'
    elif score_required and incomplete:
        result.fail_reason = ('لم يكتمل التقييم العملي' if program.pass_method == 'Practical'
                              else 'لم تكتمل الاختبارات أو الدرجات المطلوبة')
    elif score_required and (program.pass_score is None or not 0 <= program.pass_score <= 100):
        result.fail_reason = 'حدد درجة النجاح في إعدادات البرنامج'
    else:
        reasons = []
        if attendance_required and attendance < program.attendance_threshold:
            reasons.append('نسبة الحضور أقل من الحد الأدنى')
        if score_required and result.final_score < program.pass_score:
            reasons.append('الدرجة أقل من درجة النجاح')
        result.status = 'Failed' if reasons else 'Passed'
        result.fail_reason = '، '.join(reasons)
    result.save()


def _sessions_hours(sessions):
    return sum((Decimal(str(session.actual_hours)) for session in sessions), Decimal(0))


def recalc_group_hours(group):
    """يعيد احتساب ساعات وأيام كل مدرب/منسق من جلسات المجموعة (المنفذة فعليًا أو المجدولة)."""
    sessions = list(
        EventSession.objects.filter(day__group=group, counts_as_training=True)
        .exclude(execution_status__in=['NotExecuted', 'Rescheduled']).select_related('day', 'trainer'))
    for row in group.trainers.all():
        if row.trainer_id:
            matched = [s for s in sessions if s.trainer_id == row.trainer_id]
        elif row.trainer_file_number:
            matched = [s for s in sessions
                       if s.trainer and s.trainer.file_number == row.trainer_file_number]
        else:
            matched = []
        GroupTrainer.objects.filter(pk=row.pk).update(
            calculated_hours=_sessions_hours(matched).quantize(Decimal('0.01')),
            calculated_days=len({s.day_id for s in matched}))
    for row in group.coordinators.all():
        start = row.from_date or group.start_date
        end = row.to_date or group.end_date
        matched = [s for s in sessions if start <= s.day.date <= end]
        GroupCoordinator.objects.filter(pk=row.pk).update(
            calculated_hours=_sessions_hours(matched).quantize(Decimal('0.01')),
            calculated_days=len({s.day_id for s in matched}))


def day_team_hours(group, day):
    """ساعات مدربي ومنسقي المجموعة ليوم محدد — للعرض في التقرير اليومي."""
    sessions = [s for s in day.sessions.all()
                if s.counts_as_training and s.execution_status not in {'NotExecuted', 'Rescheduled'}]
    trainers = []
    for row in group.trainers.all():
        if row.trainer_id:
            matched = [s for s in sessions if s.trainer_id == row.trainer_id]
        elif row.trainer_file_number:
            matched = [s for s in sessions
                       if s.trainer and s.trainer.file_number == row.trainer_file_number]
        else:
            matched = []
        trainers.append({'row': row, 'hours': _sessions_hours(matched)})
    coordinators = []
    for row in group.coordinators.all():
        start = row.from_date or group.start_date
        end = row.to_date or group.end_date
        if start <= day.date <= end:
            coordinators.append({'row': row, 'hours': _sessions_hours(sessions)})
        else:
            coordinators.append({'row': row, 'hours': Decimal(0)})
    return trainers, coordinators


def scoped_operation_groups(user):
    """مجموعات التنفيذ المرئية للمستخدم: الإدارة ترى الكل، والمنسق مجموعات تكليفه/مركزه/وحدته."""
    queryset = EventGroup.objects.all()
    if user.is_global or user.has_cap(Caps.TRAINING_COORDINATION):
        return queryset
    scope = Q(event__created_by=user)
    if user.org_unit_id:
        scope |= Q(unit_allocations__target_unit__org_unit_code=user.org_unit.code)
        scope |= Q(unit_allocations__isnull=True, event__target_units__org_unit_code=user.org_unit.code)
    if user.employee_file_number:
        # المنسق يتولى المجموعات المسندة إليه أو مجموعات مركزه المرتبط.
        scope |= Q(event__owner_file_number=user.employee_file_number)
        scope |= Q(coordinators__coordinator_file_number=user.employee_file_number)
        scope |= Q(coordinators__coordinator__file_number=user.employee_file_number)
        coordinator = Coordinator.objects.filter(
            file_number=user.employee_file_number, is_active=True).first()
        if coordinator:
            scope |= Q(center__in=coordinator.centers.all())
    return queryset.filter(scope).distinct()


def accessible_groups(user):
    groups = scoped_operation_groups(user)
    if user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_ASSESSMENT, Caps.TRAINING_SUPERVISE,
                    Caps.TRAINING_APPROVE):
        return EventGroup.objects.filter(Q(pk__in=groups) | Q(event__in=scoped_events(user)))
    return groups


def _results_state_label(group):
    """حالة نتائج المجموعة من العدّادات المسبقة: لم تُحتسب / بانتظار الاعتماد / معتمدة."""
    if not group.results_total:
        return 'لم تُحتسب'
    return 'معتمدة' if group.results_approved == group.results_total else 'بانتظار الاعتماد'


def _results_state_tone(group):
    if not group.results_total:
        return 'muted'
    return 'ok' if group.results_approved == group.results_total else 'warn'


class OperationsListView(CapabilityRequiredMixin, TableMixin):
    """تنسيق التدريب: مجموعات التنفيذ مكلف بها المنسقون — للإدارة كل المنسقين."""

    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'تنسيق-التدريب'
    table_export_title = 'تنسيق التدريب'
    table_audit_entity = 'EventGroup'
    table_search_fields: ClassVar[list[str]] = ['event__code', 'event__name', 'name', 'center__name']
    table_columns: ClassVar[list[Column]] = [
        Column('event', 'الحدث', filter_field='event__name', sort_field='event__name',
               sub=lambda o: o.event.program.name,
               export=lambda o: f'{o.event.code} — {o.event.name}'),
        Column('name', 'المجموعة', sort_field='name'),
        Column('coordinators', 'المنسقون', filter='select',
               filter_field='coordinators__coordinator_file_number',
               export=lambda o: '، '.join(
                   row.name or (row.coordinator.full_name if row.coordinator_id else '')
                   or row.coordinator_file_number
                   for row in o.coordinators.all()) or '—'),
        Column('dates', 'الفترة', filter='none', export=lambda o: f'{o.start_date} — {o.end_date}'),
        Column('center', 'المركز/الجهة', filter='none',
               export=lambda o: (o.center.name if o.center else
                                 (o.external_entity.name if o.external_entity else '—'))),
        Column('capacity', 'السعة', filter='none', align='end', sort_field='capacity'),
        Column('confirmed', 'المؤكد', filter='none', align='end',
               export=lambda o: sum(1 for row in o.nominations.all() if row.status == 'Confirmed')),
        Column('results_state', 'النتائج', filter='none', align='end',
               export=_results_state_label, tone=_results_state_tone),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_column_options(self, column):
        if column.key != 'coordinators':
            return super().get_column_options(column)
        options, seen = [], set()
        for row in (GroupCoordinator.objects.select_related('coordinator')
                    .exclude(coordinator_file_number='')
                    .order_by('coordinator_file_number')):
            if row.coordinator_file_number in seen:
                continue
            seen.add(row.coordinator_file_number)
            label = (row.name or (row.coordinator.full_name if row.coordinator_id else '')
                     or row.coordinator_file_number)
            options.append({'value': row.coordinator_file_number,
                            'label': f'{label} — {row.coordinator_file_number}'})
        return options

    def _scoped_queryset(self):
        active_q = ((Q(results__nomination__isnull=True) | Q(results__nomination__status='Confirmed'))
                    & ~Q(results__group__status=Statuses.CANCELLED))
        queryset = scoped_operation_groups(self.request.user).select_related(
            'event', 'event__program', 'center', 'hall', 'external_entity',
        ).prefetch_related('coordinators__coordinator', 'readiness', 'nominations',
                           'event__evaluation_links__template').annotate(
            results_total=Count('results', filter=active_q, distinct=True),
            results_approved=Count('results', filter=active_q & Q(results__approved=True),
                                   distinct=True))
        return queryset.order_by('start_date')

    def _work_state(self):
        """العرض الافتراضي لمتابعة التنفيذ: المجموعات الجارية اليوم."""
        if 'work' in self.request.GET:
            return self.request.GET.get('work', '').strip()
        return 'current'

    def apply_work_state(self, queryset, state):
        today = timezone.localdate()
        if state == 'current':
            return queryset.filter(start_date__lte=today, end_date__gte=today)
        if state == 'upcoming':
            return queryset.filter(start_date__gt=today)
        if state == 'finished':
            return queryset.filter(end_date__lt=today)
        return queryset

    def get_base_queryset(self):
        return self.apply_work_state(self._scoped_queryset(), self._work_state())

    def get_row_url(self, obj):
        return reverse('training:group_workspace', args=[obj.pk])

    def get_row_actions(self, obj):
        workspace = reverse('training:group_workspace', args=[obj.pk])
        actions = [
            {'label': 'الحضور', 'icon': 'check',
             'url': f'{workspace}?tab=attendance'},
            {'label': 'التقرير اليومي', 'icon': 'calendar',
             'url': f'{workspace}?tab=report'},
            {'label': 'الدرجات', 'icon': 'award',
             'url': f'{workspace}?tab=tests'},
            {'label': 'الحدث', 'icon': 'eye',
             'url': f"{reverse('training:event_detail', args=[obj.event_id])}?tab=operations"},
        ]
        if self.request.user.has_any(Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT):
            for link in obj.event.evaluation_links.all():
                if link.audience != 'Trainee':
                    continue
                actions.append({'label': f'طباعة: {link.template.name}', 'icon': 'print',
                                'url': f"{reverse('training:evaluation_paper_print')}?link={link.pk}&group={obj.pk}"})
                actions.append({'label': f'استمارات: {link.template.name}', 'icon': 'edit',
                                'url': f"{reverse('training:evaluation_paper')}?link={link.pk}"})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        base = self._scoped_queryset()
        today = timezone.localdate()
        state = self._work_state()
        specs = [
            ('current', 'جارية اليوم', base.filter(start_date__lte=today, end_date__gte=today)),
            ('upcoming', 'قادمة', base.filter(start_date__gt=today)),
            ('finished', 'منتهية', base.filter(end_date__lt=today)),
            ('all', 'الكل', base),
        ]
        current = state or 'all'
        context.update(
            page_title='تنسيق التدريب',
            page_subtitle='مجموعات التنفيذ المكلف بها المنسقون — الحضور والتقارير اليومية والنتائج',
            page_icon='users',
            table_quick_filters=[
                {
                    'label': label,
                    'url': self.table_url(work=(None if key == 'all' else key)),
                    'count': queryset.count(),
                    'active': current == key,
                }
                for key, label, queryset in specs
            ],
        )
        return context


def annotate_day_sheet_status(days, group):
    """يعيد قائمة الأيام مع بيان وجود تسجيل حضور لكل يوم — تُعرض في قوائم الأيام المنسدلة."""
    recorded_days = set(group.attendance_sheets.filter(records__isnull=False).values_list('day_id', flat=True))
    day_list = list(days)
    for day in day_list:
        day.sheet_label = 'مسجّل' if day.pk in recorded_days else 'بدون تسجيل'
    return day_list


def selected_day(days, day_id):
    if str(day_id).isdecimal():
        return days.filter(pk=day_id).first()
    return days.filter(date=timezone.localdate()).first() or days.first()


def attendance_day_state(group, day_id, ensure=False):
    """Read the selected day's attendance without creating sheets or records."""
    days = group.days.order_by('date')
    day = selected_day(days, day_id)
    sheet = AttendanceSheet.objects.filter(group=group, day=day).first() if day else None
    records = list(sheet.records.select_related('nomination')) if sheet else []
    return annotate_day_sheet_status(days, group), day, sheet, records


def attendance_lock_state(group):
    """(سبب قفل الحضور أو ''، وهل تُعرض روابط النتائج والشهادات)."""
    if group.status == Statuses.CANCELLED or group.event.status == Statuses.CANCELLED:
        return 'المجموعة أو الحدث ملغى؛ الحضور للعرض فقط.', False
    if group.event.status == Statuses.PENDING_RESULTS:
        return 'النتائج قيد المراجعة. أرجع النتائج للتعديل أولًا.', True
    if group.event.status in {Statuses.COMPLETED, Statuses.CLOSED}:
        return 'اكتمل الحدث. تراجع عن اعتماد النتائج قبل تعديل الحضور.', True
    if group.results.filter(approved=True).exists() or group.certificates.filter(revoked=False).exists():
        return ('الحضور مقفل لارتباطه بنتائج معتمدة أو شهادات سارية. '
                'أعد النتائج للمراجعة وألغِ الشهادات المرتبطة قبل التعديل.'), True
    return '', False


def attendance_workspace_context(group, day_id, posted=None):
    days, day, sheet, records = attendance_day_state(group, day_id)
    lock_text, lock_links = attendance_lock_state(group)
    saved = {record.employee_file_number: record for record in records}
    totals = {row['file_number']: row for row in attendance_summary(group)}
    rows = []
    for nomination in group.nominations.filter(status='Confirmed').order_by('employee_name', 'pk'):
        record = saved.get(nomination.employee_file_number)
        values = {
            'nomination': str(nomination.pk), 'employee': nomination.employee_name,
            'status': record.status if record else '',
            'check_in': pdf_time(record.check_in) if record and record.check_in else '',
            'check_out': pdf_time(record.check_out) if record and record.check_out else '',
            'notes': record.notes if record else '',
        }
        if posted:
            if posted.get('nomination') == str(nomination.pk):
                for key in ('status', 'check_in', 'check_out', 'notes'):
                    values[key] = posted.get(key, values[key])
            else:
                for key in ('status', 'check_in', 'check_out', 'notes'):
                    values[key] = posted.get(f'nom_{nomination.pk}_{key}', values[key])
        rows.append({'nomination': nomination, 'record': record,
                     'total': totals.get(nomination.employee_file_number),
                     'values': values, 'preset': json.dumps(values, ensure_ascii=False)})
    recorded = sum(bool(row['record']) for row in rows)
    att_counts = {}
    for record in records:
        att_counts[record.status] = att_counts.get(record.status, 0) + 1
    zero_hour_count = sum(
        1 for record in records
        if record.status in {'Present', 'Partial'} and not record.actual_hours)
    return {'days': days, 'day': day, 'sheet': sheet, 'attendance_rows': rows,
            'records': records, 'recorded_count': recorded, 'roster_count': len(rows),
            'missing_count': len(rows) - recorded, 'att_counts': att_counts,
            'zero_hour_count': zero_hour_count,
            'attendance_lock': lock_text, 'attendance_lock_links': lock_links,
            'attendance_statuses': ATTENDANCE_STATUS_CHOICES,
            'attendance_return': workspace_url(group, 'attendance', day=day.pk) if day else workspace_url(group, 'attendance'),
            'sheet_version': sheet.updated_at.isoformat() if sheet else '',
            'day_hours': day_training_hours(day)}


def attendance_summary(group):
    """ملخص الحضور لكل موظف: الساعات والأيام والنسبة الموحدة.

    القاعدة: النسبة = الساعات المحتسبة ÷ الساعات المطلوبة. وإذا لم تكن للمجموعة
    ساعات مجدولة (لا جلسات) تُحتسب من أيام التسجيل (حضور ÷ حضور+غياب)، حتى لا
    يُصنَّف حاضر بلا ساعات تلقائيًا كمتخلف. الحضور بلا ساعات على يوم بلا جلسات
    يُضاف له متوسط ساعات اليوم المجدول إن وُجدت أيام أخرى.
    تُحتسب فقط سجلات الموظفين ذوي ترشيح مؤكد في المجموعة، وتُستبعد المجموعة الملغاة.
    """
    if group.status == Statuses.CANCELLED or group.event.status == Statuses.CANCELLED:
        return []
    confirmed = {
        nomination.employee_file_number: nomination
        for nomination in group.nominations.filter(status='Confirmed').order_by('pk')
    }
    required = required_hours(group)
    scheduled = scheduled_hours(group)
    scheduled_days = sum(
        1 for day in group.days.prefetch_related('sessions') if day_training_hours(day) > 0)
    missing_day_share = scheduled / scheduled_days if scheduled and scheduled_days else Decimal(0)
    summary = {}
    sheets = group.attendance_sheets.prefetch_related('records__nomination')
    for sheet in sheets:
        for record in sheet.records.all():
            nomination = confirmed.get(record.employee_file_number)
            if nomination is None:
                continue
            item = summary.setdefault(record.employee_file_number, {
                'file_number': record.employee_file_number,
                'name': nomination.employee_name,
                'org_unit_name': nomination.org_unit_name,
                'hours': Decimal(0), 'present_days': 0, 'absent_days': 0,
            })
            if record.status in {'Present', 'Partial'}:
                item['present_days'] += 1
                item['hours'] += record.actual_hours or missing_day_share
            else:
                item['hours'] += record.actual_hours
                if record.status == 'Absent':
                    item['absent_days'] += 1
    rows = []
    for item in summary.values():
        item['required_hours'] = required
        if scheduled > 0 and required > 0:
            percent = item['hours'] / required * 100
        else:
            tracked = item['present_days'] + item['absent_days']
            percent = Decimal(item['present_days']) / tracked * 100 if tracked else Decimal(0)
        item['percent'] = min(Decimal(100), percent.quantize(Decimal('0.01')))
        rows.append(item)
    return sorted(rows, key=lambda row: row['file_number'])


def recalculate_attendance(group):
    calculate_group_results(group)


def workspace_url(group, tab='overview', **params):
    """رابط قسم داخل ملف تنسيق المجموعة."""
    query = {'tab': tab, **params}
    return f"{reverse('training:group_workspace', args=[group.pk])}?{urlencode(query)}"


def group_completion_metrics(group):
    """مؤشرات الإتمام المحسوبة: عدد المتدربين ومتوسط الحضور والساعات الفعلية.
    متوسط الحضور يُحسب من الملخص الحديث (attendance_summary) لا من الحقل المخزّن."""
    trainees = group.nominations.filter(status='Confirmed').count()
    summary = attendance_summary(group)
    attendance = (sum((row['percent'] for row in summary), Decimal(0)) / len(summary)
                  if summary else Decimal(0))
    # التقرير النهائي لا يحتسب الجلسات المخططة.
    actual_hours = sum(
        (Decimal(str(session.actual_hours))
         for session in EventSession.objects.filter(
             day__group=group, counts_as_training=True, execution_status='Executed')),
        Decimal(0)).quantize(Decimal('0.1'))
    return {
        'trainees_count': trainees,
        'attendance_percent': Decimal(attendance).quantize(Decimal('0.01')),
        'actual_hours': actual_hours,
    }


def apply_group_ops(request, event, action, group=None):
    """عمليات تشغيل المجموعة (الجاهزية/المشكلات/الإتمام) — مشتركة بين تبويب
    العمليات في شاشة الحدث وملف تنسيق المجموعة. ترسل الرسائل بنفسها."""
    if not request.user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS):
        raise PermissionDenied('لا تملك صلاحية إدارة تشغيل المجموعات.')
    with transaction.atomic():
        event = TrainingEvent.objects.select_for_update().get(pk=event.pk)
        if action == 'resolve-issue':
            issue_row = get_object_or_404(
                GroupIssue.objects.only('group_id'), pk=request.POST.get('issue'),
                group__event=event,
            )
            if group is not None and issue_row.group_id != group.pk:
                raise PermissionDenied('هذه المشكلة خارج نطاق مجموعتك.')
            group = (EventGroup.objects.select_for_update()
                     .only('pk', 'status', 'name').get(pk=issue_row.group_id))
        else:
            if group is None:
                group = get_object_or_404(
                    EventGroup, pk=request.POST.get('group'), event=event)
            group = (EventGroup.objects.select_for_update()
                     .only('pk', 'status', 'name').get(pk=group.pk))
        if not accessible_groups(request.user).filter(pk=group.pk).exists():
            raise PermissionDenied
        if group_ops_locked(group, event):
            messages.error(request, 'لا يمكن تعديل تشغيل المجموعة بعد إلغائها أو إغلاق الحدث/اعتماده أو دخوله مرحلة النتائج.')
            return
        if action == 'withdraw-completion':
            report = get_object_or_404(GroupCompletionReport, group=group)
            audit(actor=request.user, action='WithdrawCompletion', module='training',
                  entity='EventGroup', entity_id=group.pk, request=request,
                  details=f'{report.submitted_by} · {report.submitted_at} · {report.trainees_count} · '
                          f'{report.actual_hours} · {report.attendance_percent} · {report.notes}')
            report.delete()
            messages.success(request, 'سُحب تقرير الإتمام. يمكنك إعداده مجددًا بعد التصحيح.')
            return
        if action == 'resolve-issue':
            issue = get_object_or_404(
                GroupIssue.objects.select_for_update(), pk=issue_row.pk, group=group)
            if issue.status == 'Resolved':
                messages.info(request, 'المشكلة محلولة بالفعل.')
            else:
                issue.status = 'Resolved'
                issue.resolution = request.POST.get('resolution', '').strip()[:2000]
                issue.resolved_by = request.user.username
                issue.resolved_at = timezone.now()
                issue.save(update_fields=['status', 'resolution', 'resolved_by', 'resolved_at'])
                audit(actor=request.user, action='GroupIssueResolved', module='training',
                      entity='GroupIssue', entity_id=issue.pk, details=issue.group.name, request=request)
                messages.success(request, 'تم حل المشكلة.')
            return
        if action == 'save-readiness':
            readiness_row, _ = GroupReadiness.objects.update_or_create(
                group=group,
                defaults={
                    'hall_ready': request.POST.get('hall_ready') == 'on',
                    'equipment_ready': request.POST.get('equipment_ready') == 'on',
                    'trainer_ready': request.POST.get('trainer_ready') == 'on',
                    'notes': request.POST.get('notes', '').strip()[:500],
                    'confirmed_by': request.user.username,
                    'confirmed_at': timezone.now(),
                },
            )
            audit(actor=request.user, action='GroupReadinessConfirmed', module='training',
                  entity='GroupReadiness', entity_id=readiness_row.pk,
                  details=group.name, request=request)
            messages.success(request, 'تم تحديث جاهزية المجموعة.')
        elif action == 'add-issue':
            description = request.POST.get('description', '').strip()
            if not description:
                messages.error(request, 'وصف المشكلة مطلوب.')
                return
            categories = {key for key, _ in GroupIssue._meta.get_field('category').choices}
            category = request.POST.get('category', 'Other') or 'Other'
            if category not in categories:
                messages.error(request, 'تصنيف المشكلة غير صحيح.')
                return
            issue = GroupIssue.objects.create(
                group=group, category=category,
                description=description, reported_by=request.user.username, status='Open',
            )
            audit(actor=request.user, action='GroupIssueCreated', module='training',
                  entity='GroupIssue', entity_id=issue.pk, details=group.name, request=request)
            messages.success(request, 'تم تسجيل المشكلة التشغيلية.')
        elif action == 'submit-completion':
            metrics = group_completion_metrics(group)
            GroupCompletionReport.objects.update_or_create(
                group=group,
                defaults={
                    'trainees_count': metrics['trainees_count'],
                    'actual_hours': metrics['actual_hours'],
                    'attendance_percent': metrics['attendance_percent'],
                    'notes': request.POST.get('notes', '').strip(),
                    'submitted_by': request.user.username,
                    'submitted_at': timezone.now(),
                },
            )
            audit(actor=request.user, action='GroupCompletionSubmitted', module='training',
                  entity='GroupCompletionReport', entity_id=group.pk,
                  details=f'{group.name}: {metrics["trainees_count"]} متدرب', request=request)
            messages.success(request, 'تم إنشاء تقرير إتمام المجموعة.')


class AttendanceView(CapabilityRequiredMixin, View):
    """نقطة حفظ كشف الحضور — العرض داخل قسم «الحضور» في ملف تنسيق المجموعة."""

    capability = Caps.TRAINING_VIEW

    def get_group(self):
        group = get_object_or_404(
            EventGroup.objects.select_related('event', 'event__program', 'center', 'hall', 'external_entity')
            .prefetch_related('days', 'nominations'),
            pk=self.kwargs['pk'],
        )
        if not accessible_groups(self.request.user).filter(pk=group.pk).exists():
            raise PermissionDenied('هذه المجموعة خارج نطاق صلاحيتك التنظيمية.')
        return group

    def get(self, request, pk):
        group = self.get_group()
        params = {}
        for key in ('day',):
            if request.GET.get(key):
                params[key] = request.GET[key]
        return redirect(workspace_url(group, 'attendance', **params))

    def _post_redirect(self, group, day, **extra):
        """يحترم ?next= لعودة المستخدم إلى صفحة التنسيق الموحّدة بعد الحفظ."""
        target = safe_redirect_target(self.request, self.request.POST.get('next'), '')
        return target or workspace_url(group, 'attendance', day=day.pk, **extra)

    def _invalid(self, request, group, day, error, action):
        # Render the same workspace and reopen its modal, preserving entered values.
        request.GET = request.GET.copy()
        request.GET.update({'tab': 'attendance', 'day': str(day.pk)})
        view = GroupWorkspaceView()
        view.setup(request, pk=group.pk)
        modal = 'attendance-person' if action == 'save-record' else 'attendance-bulk'
        context = view.get_context_data(attendance_error=error, attendance_post=request.POST,
                                       attendance_error_modal=modal)
        return view.render_to_response(context, status=400)

    @transaction.atomic
    def post(self, request, pk):
        group = self.get_group()
        if not request.user.has_cap(Caps.TRAINING_OPERATIONS):
            raise PermissionDenied
        event = TrainingEvent.objects.select_for_update().get(pk=group.event_id)
        group = EventGroup.objects.select_for_update().get(pk=group.pk)
        group.event = event
        day = get_object_or_404(EventDay, pk=request.POST.get('day'), group=group)
        sheet = AttendanceSheet.objects.filter(group=group, day=day).first()
        action = request.POST.get('action', '') or 'save'
        if action not in {'save', 'save-record', 'delete-record'}:
            raise PermissionDenied('إجراء حضور غير معروف.')
        error, _ = attendance_lock_state(group)
        if error:
            messages.error(request, error)
            return redirect(self._post_redirect(group, day))
        if 'sheet_version' in request.POST and request.POST['sheet_version'] != (sheet.updated_at.isoformat() if sheet else ''):
            messages.error(request, 'تغير الكشف بواسطة مستخدم آخر. حدّث الصفحة وراجع البيانات قبل الحفظ.')
            return redirect(self._post_redirect(group, day))

        nominations = list(group.nominations.filter(status='Confirmed').order_by('pk'))
        saved = {r.employee_file_number: r for r in sheet.records.all()} if sheet else {}
        individual = action in {'save-record', 'delete-record'}
        if individual:
            nominations = [n for n in nominations if str(n.pk) == request.POST.get('nomination')]
            if not nominations:
                raise PermissionDenied('المتدرب غير مؤكد في هذه المجموعة.')
        if action == 'delete-record':
            record = saved.get(nominations[0].employee_file_number)
            if record:
                details = f'{group.code} · {day.date} · {record.employee_file_number} · {record.status}'
                record.delete()
                sheet.save()
                audit(actor=request.user, action='AttendanceRecordDeleted', module='training',
                      entity='AttendanceSheet', entity_id=sheet.pk, details=details, request=request)
            recalculate_attendance(group)
            messages.success(request, 'ألغي التسجيل؛ سيظهر المتدرب بحالة «لم يُسجّل» حتى تسجيله مجددًا.')
            return redirect(self._post_redirect(group, day))

        updates = []
        for nomination in nominations:
            record = saved.get(nomination.employee_file_number)
            prefix = '' if individual else f'nom_{nomination.pk}_'
            if not individual and prefix + 'status' not in request.POST and record:
                prefix = f'rec_{record.pk}_'  # Existing links/forms remain compatible.
            if prefix + 'status' not in request.POST:
                continue
            status = request.POST.get(prefix + 'status', '')
            if not status and not record:
                continue
            values, error = self._record_values(request.POST, prefix, status, day)
            if error:
                return self._invalid(request, group, day, f'{nomination.employee_name}: {error}', action)
            updates.append((nomination, record, values))
        if not updates:
            return self._invalid(request, group, day, 'اختر متدربًا وسجّل حالته قبل الحفظ.', action)

        if sheet is None:
            sheet = AttendanceSheet.objects.create(group=group, day=day)
        changes = []
        for nomination, record, values in updates:
            before = record.status if record else 'NotRecorded'
            AttendanceRecord.objects.update_or_create(sheet=sheet, employee_file_number=nomination.employee_file_number,
                defaults={'nomination': nomination, 'employee_name': nomination.employee_name,
                          'org_unit_code': nomination.org_unit_code, 'org_unit_name': nomination.org_unit_name, **values})
            changes.append(f'{nomination.employee_file_number}: {before} -> {values["status"]}')
        sheet.save()
        recalculate_attendance(group)
        audit(actor=request.user, action='AttendanceSaved', module='training', entity='AttendanceSheet',
              entity_id=sheet.pk, details=f'{group.code} · {day.date} · ' + '; '.join(changes), request=request)
        messages.success(request, 'تم حفظ الحضور واحتساب النسب مباشرة.')
        return redirect(self._post_redirect(group, day))

    @staticmethod
    def _record_hours(check_in, check_out):
        if not check_in or not check_out:
            return Decimal('0')
        minutes = check_out.hour * 60 + check_out.minute - check_in.hour * 60 - check_in.minute
        if minutes < 0:
            minutes += 24 * 60
        return (Decimal(minutes) / 60).quantize(Decimal('0.01'))

    def _record_values(self, data, prefix, status, day):
        if status not in {key for key, _ in ATTENDANCE_STATUS_CHOICES}:
            return None, 'اختر حالة حضور صحيحة؛ استخدم إلغاء التسجيل لإزالة السجل.'
        raw_in, raw_out = data.get(prefix + 'check_in', ''), data.get(prefix + 'check_out', '')
        try:
            check_in, check_out = parse_time(raw_in) if raw_in else None, parse_time(raw_out) if raw_out else None
        except ValueError:
            return None, 'وقت الحضور أو الانصراف غير صحيح.'
        if (raw_in and check_in is None) or (raw_out and check_out is None):
            return None, 'وقت الحضور أو الانصراف غير صحيح.'
        if status in {'Absent', 'Apology'}:
            check_in = check_out = None
            hours = Decimal('0')
        else:
            if bool(check_in) != bool(check_out):
                return None, 'أدخل وقتي الحضور والانصراف معًا.'
            duration = self._record_hours(check_in, check_out)
            scheduled = day_training_hours(day)
            if check_in and not duration:
                return None, 'وقت الحضور والانصراف لا يمكن أن يتساويا.'
            if status == 'Partial':
                if not duration:
                    return None, 'الحضور الجزئي يتطلب وقتي الحضور والانصراف.'
                hours = min(duration, scheduled) if scheduled else duration
            else:
                # «حاضر» يُحتسب بساعات اليوم كاملة — أوقات الحضور والانصراف لا تُنقصها.
                if not scheduled and not duration:
                    return None, 'لا توجد ساعات مجدولة لهذا اليوم؛ أدخل وقتي الحضور والانصراف.'
                hours = scheduled or duration
        return {'status': status, 'check_in': check_in, 'check_out': check_out,
                'actual_hours': hours, 'notes': data.get(prefix + 'notes', '')[:300]}, ''


def day_execution_state(request, group):
    """تنفيذ يوم المجموعة: الجلسات + كشف الحضور + ساعات الفريق."""
    days = group.days.order_by('date')
    day_id = request.GET.get('day')
    day = selected_day(days, day_id)
    sessions = sheet = records = None
    trainers = coordinators = []
    att_summary = {}
    if day:
        sessions = day.sessions.select_related('trainer').order_by('start_time', 'id')
        sheet = AttendanceSheet.objects.filter(group=group, day=day).first()
        if sheet:
            records = list(sheet.records.all())
            for record in records:
                att_summary[record.status] = att_summary.get(record.status, 0) + 1
            att_summary['total'] = len(records)
        trainers, coordinators = day_team_hours(group, day)
    return {
        'days': annotate_day_sheet_status(days, group), 'day': day,
        'sessions': sessions,
        'sheet': sheet, 'records': records, 'att_summary': att_summary,
        'day_trainers': trainers, 'day_coordinators': coordinators,
    }


class DayExecutionView(CapabilityRequiredMixin, View):
    """نقطة حفظ تنفيذ جلسات اليوم — العرض داخل قسم «تنفيذ اليوم» في ملف تنسيق المجموعة."""

    capability = Caps.TRAINING_VIEW

    def get_group(self):
        group = get_object_or_404(
            EventGroup.objects.select_related('event', 'event__program', 'center', 'hall',
                                              'external_entity')
            .prefetch_related('days__sessions__trainer', 'trainers__trainer', 'coordinators'),
            pk=self.kwargs['pk'],
        )
        if not accessible_groups(self.request.user).filter(pk=group.pk).exists():
            raise PermissionDenied('هذه المجموعة خارج نطاق صلاحيتك التنظيمية.')
        return group

    def get(self, request, pk):
        group = self.get_group()
        params = {'day': request.GET['day']} if request.GET.get('day') else {}
        return redirect(workspace_url(group, 'report', **params))

    @transaction.atomic
    def post(self, request, pk):
        group = self.get_group()
        event = TrainingEvent.objects.select_for_update().get(pk=group.event_id)
        group = EventGroup.objects.select_for_update().get(pk=group.pk)
        group.event = event
        day = get_object_or_404(EventDay, pk=request.POST.get('day'), group=group)
        back = (safe_redirect_target(request, request.POST.get('next'), '')
                or workspace_url(group, 'report', day=day.pk))
        action = request.POST.get('action', '')

        if action != 'session':
            messages.error(request, 'إجراء غير معروف.')
            return redirect(back)
        if not request.user.has_cap(Caps.TRAINING_OPERATIONS):
            raise PermissionDenied
        if group_ops_locked(group, event):
            messages.error(request, 'لا يمكن تعديل تنفيذ اليوم لمجموعة ملغاة أو حدث في مرحلة نهائية.')
            return redirect(back)
        session = get_object_or_404(EventSession, pk=request.POST.get('session'), day=day)
        status = request.POST.get('execution_status', session.execution_status)
        if status not in {key for key, _ in EventSession.EXECUTION_CHOICES}:
            messages.error(request, 'حالة تنفيذ غير صحيحة.')
            return redirect(back)
        reason = request.POST.get('unexecuted_reason', '').strip()[:400]
        if status in {'NotExecuted', 'Rescheduled'} and not reason:
            messages.error(request, 'يجب ذكر سبب عدم التنفيذ أو إعادة الجدولة.')
            return redirect(back)
        raw_start = (request.POST.get('actual_start_time') or '').strip()
        raw_end = (request.POST.get('actual_end_time') or '').strip()
        raw_rescheduled = (request.POST.get('rescheduled_date') or '').strip()
        try:
            actual_start = parse_time(raw_start) if raw_start else None
            actual_end = parse_time(raw_end) if raw_end else None
            rescheduled = parse_date(raw_rescheduled) if raw_rescheduled else None
        except (ValueError, TypeError):
            actual_start = actual_end = rescheduled = None
            raw_start = raw_end = raw_rescheduled = 'invalid'
        if (raw_start and actual_start is None) or (raw_end and actual_end is None) or (
                raw_rescheduled and rescheduled is None):
            messages.error(request, 'وقت أو تاريخ غير صحيح.')
            return redirect(back)
        if status == 'Executed' and actual_start and actual_end and actual_end <= actual_start:
            messages.error(request, 'وقت الانتهاء الفعلي يجب أن يكون بعد وقت البدء الفعلي.')
            return redirect(back)
        if status == 'Rescheduled':
            if not rescheduled:
                messages.error(request, 'حدد تاريخ إعادة الجدولة للجلسة.')
                return redirect(back)
            if rescheduled < group.start_date or rescheduled > group.end_date:
                messages.error(request, 'تاريخ إعادة الجدولة يجب أن يكون ضمن فترة المجموعة.')
                return redirect(back)
            if rescheduled < timezone.localdate():
                messages.error(request, 'تاريخ إعادة الجدولة لا يمكن أن يكون في الماضي.')
                return redirect(back)
            if rescheduled == day.date or not session.start_time or not session.end_time:
                messages.error(request, 'حدد يومًا مختلفًا وتأكد من وجود توقيت للجلسة.')
                return redirect(back)
            conflict = Q(day__group=group)
            if group.hall_id:
                conflict |= Q(day__group__hall_id=group.hall_id)
            if session.trainer_id:
                conflict |= Q(trainer_id=session.trainer_id)
            overlapping = EventSession.objects.filter(
                conflict, day__date=rescheduled, start_time__lt=session.end_time,
                end_time__gt=session.start_time,
            ).exclude(day__group__status=Statuses.CANCELLED).exclude(
                execution_status__in=['NotExecuted', 'Rescheduled'])
            if overlapping.exists():
                messages.error(request, 'تعارض في موعد المجموعة أو المدرب أو القاعة في اليوم الجديد.')
                return redirect(back)
            session.day, _ = EventDay.objects.get_or_create(group=group, date=rescheduled)
            back = workspace_url(group, 'report', day=session.day_id)
        executed = status == 'Executed'
        session.execution_status = 'Pending' if status == 'Rescheduled' else status
        session.actual_start_time = actual_start if executed else None
        session.actual_end_time = actual_end if executed else None
        session.rescheduled_date = rescheduled if status == 'Rescheduled' else None
        session.unexecuted_reason = reason if status in {'NotExecuted', 'Rescheduled'} else ''
        session.executed_by = request.user.username if status == 'Executed' else ''
        session.executed_at = timezone.now() if status == 'Executed' else None
        session.save()
        recalc_group_hours(group)
        if group.attendance_sheets.filter(records__isnull=False).exists():
            recalculate_attendance(group)
        audit(actor=request.user, action='SessionExecution', module='training',
              entity='EventSession', entity_id=session.pk,
              details=(f'{group.code} · {day.date} ← {rescheduled} · {reason}' if status == 'Rescheduled'
                       else f'{group.code} · {day.date} · {session.get_execution_status_display()}'),
              request=request)
        messages.success(request, f'نُقلت الجلسة إلى {rescheduled} دون نقل الحضور.' if status == 'Rescheduled'
                         else 'تم تحديث حالة تنفيذ الجلسة وإعادة احتساب الساعات.')
        return redirect(back)


class _GroupEventSelect(forms.Select):
    """خيارات المجموعات تحمل data-event ليربطها المتصفح بقائمة الأحداث (تصفية متتالية)."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index,
                                       subindex=subindex, attrs=attrs)
        instance = getattr(value, 'instance', None)
        if instance is not None:
            option['attrs']['data-event'] = instance.event_id
        return option


def _clean_assessment_test(form, data):
    """تحققات الاختبار: نجاح ≤ عظمى، وزن موجب، والتاريخ ضمن فترة المجموعة."""
    group = data.get('group')
    max_score = data.get('max_score')
    pass_score = data.get('pass_score')
    weight = data.get('weight')
    test_date = data.get('test_date')
    if form.instance.pk and form.instance.scores.exists():
        if group and form.instance.group_id != group.pk:
            form.add_error('group', 'لا يمكن نقل اختبار له درجات مسجلة.')
        if max_score is not None and form.instance.scores.filter(score__gt=max_score).exists():
            form.add_error('max_score', 'توجد درجة مسجلة أكبر من الدرجة العظمى الجديدة.')
    if max_score is not None and max_score <= 0:
        form.add_error('max_score', 'الدرجة العظمى يجب أن تكون أكبر من صفر.')
    if pass_score is not None:
        if pass_score < 0:
            form.add_error('pass_score', 'درجة النجاح لا يمكن أن تكون سالبة.')
        elif max_score is not None and pass_score > max_score:
            form.add_error('pass_score', 'درجة النجاح لا تتجاوز الدرجة العظمى.')
    if weight is not None and weight <= 0:
        form.add_error('weight', 'الوزن النسبي يجب أن يكون أكبر من صفر.')
    if group is not None and test_date and (test_date < group.start_date or test_date > group.end_date):
        form.add_error('test_date', 'تاريخ الاختبار يجب أن يكون ضمن فترة المجموعة.')
    if group is not None and assessment_locked_for_group(group):
        form.add_error('group', 'لا يمكن إضافة أو تعديل اختبار لحدث أو مجموعة مقفلة في هذه المرحلة.')
    event = data.get('event')
    if event is not None and group is not None and group.event_id != event.pk:
        form.add_error('group', 'المجموعة المختارة لا تتبع الحدث المحدد.')


def assessment_form_class(user, event_pk=None):
    """نموذج الاختبار: حدث → مجموعة بتصفية متتالية، وكلتاهما مقيدتان بنطاق المستخدم."""
    form_class = build_model_form(
        AssessmentTest,
        ['group', 'name', 'test_type', 'test_date', 'max_score', 'pass_score',
         'weight', 'counts_for_result', 'notes'],
        extra_clean=_clean_assessment_test,
    )
    events = (scoped_events(user).exclude(status__in=LOCKED_EVENT_STATUSES)
              .filter(groups__isnull=False).distinct())
    if event_pk:
        try:
            event_id = int(event_pk)
        except (TypeError, ValueError):
            event_id = None
        if event_id and events.filter(pk=event_id).exists():
            events = events.filter(pk=event_id)
    event_field = forms.ModelChoiceField(
        queryset=events.order_by('-start_date'), label='الحدث', required=False,
        empty_label='— اختر الحدث —',
        widget=forms.Select(attrs={'class': 'select'}))
    event_field.label_from_instance = lambda event: f'{event.code} — {event.name}'
    form_class.base_fields = OrderedDict(
        [('event', event_field)] + list(form_class.base_fields.items()))

    group_field = form_class.base_fields['group']
    group_field.queryset = (
        EventGroup.objects.filter(event__in=events)
        .exclude(status=Statuses.CANCELLED)
        .select_related('event')
        .order_by('event__start_date', 'start_date', 'name'))
    group_field.widget = _GroupEventSelect(attrs=dict(group_field.widget.attrs))
    group_field.widget.attrs.update({
        'data-filter-source': 'id_event',
        'data-filter-attr': 'event',
    })

    original_init = form_class.__init__

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        if self.instance is not None and self.instance.pk:
            self.fields['event'].initial = self.instance.group.event_id

    form_class.__init__ = __init__
    return form_class


def results_sections(active):
    """روابط أقسام «النتائج والشهادات» — تُستخدم كفلاتر سريعة في كل شاشة من الشاشات الثلاث."""
    return [
        {'label': 'الاختبارات والدرجات', 'url': reverse('training:assessment'), 'active': active == 'assessment'},
        {'label': 'النتائج', 'url': reverse('training:results'), 'active': active == 'results'},
        {'label': 'الشهادات', 'url': reverse('training:certificates'), 'active': active == 'certificates'},
    ]


class AssessmentListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'الاختبارات'
    table_export_title = 'اختبارات التدريب'
    table_audit_entity = 'AssessmentTest'
    table_search_fields: ClassVar[list[str]] = ['name', 'group__name', 'group__event__code', 'group__event__name']
    table_columns: ClassVar[list[Column]] = [
        Column('name', 'الاختبار', sort_field='name'),
        Column('event', 'الحدث', filter='none', export=lambda o: f'{o.group.event.code} — {o.group.event.name}'),
        Column('group', 'المجموعة', filter_field='group__name', sort_field='group__name',
               export=lambda o: o.group.name),
        Column('test_type', 'النوع', filter='select', sort_field='test_type',
               export=lambda o: o.get_test_type_display()),
        Column('test_date', 'التاريخ', filter='none', align='end', sort_field='test_date'),
        Column('max_score', 'العظمى', filter='none', align='end', sort_field='max_score'),
        Column('pass_score', 'النجاح', filter='none', align='end', sort_field='pass_score'),
        Column('weight', 'الوزن', filter='none', align='end', sort_field='weight'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return (
            AssessmentTest.objects.filter(group__event__in=scoped_events(self.request.user))
            .select_related('group', 'group__event').order_by('-test_date')
        )

    def get_row_url(self, obj):
        return workspace_url(obj.group, 'tests', test=obj.pk)

    def get_row_actions(self, obj):
        scores_url = workspace_url(obj.group, 'tests', test=obj.pk)
        actions = [{'label': 'الدرجات', 'icon': 'edit', 'url': scores_url}]
        if self.request.user.has_cap(Caps.TRAINING_EVENTS):
            actions.append({'label': 'تعديل', 'icon': 'edit', 'modal': True,
                            'url': reverse('training:assessment_edit', args=[obj.pk])})
            actions.append({'label': 'حذف', 'icon': 'trash', 'tone': 'danger', 'modal': True,
                            'url': reverse('training:assessment_delete', args=[obj.pk])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='النتائج والشهادات',
                       page_subtitle='متابعة الاختبارات والدرجات — إدارة اختبارات كل حدث من صفحة الحدث ضمن تبويب النتائج والشهادات',
                       page_icon='award', create_url=reverse('training:assessment_create'),
                       can_create=self.request.user.has_cap(Caps.TRAINING_EVENTS),
                       table_quick_filters=results_sections('assessment'))
        return context


class AssessmentCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_EVENTS
    model = AssessmentTest
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return assessment_form_class(self.request.user, self.request.GET.get('event'))

    def _locked_redirect(self, source):
        """منع إنشاء اختبار على حدث/مجموعة مقفلة قبل عرض النموذج أو حفظه."""
        event = None
        group_pk = source.get('group')
        try:
            group_pk = int(group_pk) if group_pk else None
        except (TypeError, ValueError):
            group_pk = None
        if group_pk:
            group = (EventGroup.objects.filter(
                pk=group_pk, event__in=scoped_events(self.request.user))
                .select_related('event').first())
            if group is not None and assessment_locked_for_group(group):
                event = group.event
        if event is None:
            event_pk = source.get('event')
            try:
                event_pk = int(event_pk) if event_pk else None
            except (TypeError, ValueError):
                event_pk = None
            if event_pk:
                event = (scoped_events(self.request.user)
                         .filter(pk=event_pk, status__in=LOCKED_EVENT_STATUSES).first())
        if event is None:
            return None
        messages.error(self.request, 'لا يمكن إضافة اختبار لحدث أو مجموعة مقفلة في هذه المرحلة.')
        return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=results")

    def get(self, request, *args, **kwargs):
        blocked = self._locked_redirect(request.GET)
        return blocked or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        blocked = self._locked_redirect(request.POST)
        return blocked or super().post(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        group = None
        group_pk = self.request.GET.get('group')
        try:
            group_pk = int(group_pk) if group_pk else None
        except (TypeError, ValueError):
            group_pk = None
        if group_pk:
            group = EventGroup.objects.filter(
                pk=group_pk, event__in=scoped_events(self.request.user),
            ).select_related('event').first()
        if group is not None:
            initial['group'] = group.pk
            initial['event'] = group.event_id
        else:
            event_pk = self.request.GET.get('event')
            if event_pk:
                try:
                    initial['event'] = int(event_pk)
                except (TypeError, ValueError):
                    pass
        return initial

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        if self.object.group.results.exists():
            calculate_group_results(self.object.group)
        audit(actor=self.request.user, action='Create', module='training', entity='AssessmentTest',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم حفظ الاختبار.')
        return response

    def get_success_url(self):
        return workspace_url(self.object.group, 'tests', test=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='اختبار جديد', page_subtitle='ربط الاختبار بالمجموعة وتحديد الدرجات',
                       page_icon='award', back_url=reverse('training:assessment'))
        return context


class AssessmentUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_EVENTS
    model = AssessmentTest
    template_name = 'training/model_form.html'
    context_object_name = 'object'

    def get_queryset(self):
        return AssessmentTest.objects.filter(
            group__event__in=scoped_events(self.request.user))

    def get_form_class(self):
        return assessment_form_class(self.request.user)

    def _redirect_if_locked(self):
        if assessment_locked(self.object):
            messages.error(self.request, 'لا يمكن تعديل الاختبار بعد دخول الحدث مرحلة النتائج أو الاعتماد.')
            return redirect(workspace_url(self.object.group, 'tests', test=self.object.pk))
        return None

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        blocked = self._redirect_if_locked()
        return blocked or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        blocked = self._redirect_if_locked()
        return blocked or super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        if self.object.group.results.exists():
            calculate_group_results(self.object.group)
        audit(actor=self.request.user, action='Update', module='training', entity='AssessmentTest',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم تحديث الاختبار.')
        return response

    def get_success_url(self):
        return workspace_url(self.object.group, 'tests', test=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل الاختبار', page_subtitle=str(self.object), page_icon='award',
                       back_url=workspace_url(self.object.group, 'tests', test=self.object.pk))
        return context


class AssessmentDeleteView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_EVENTS
    template_name = 'training/confirm_action.html'
    fragment_template = 'training/partials/confirm_action_fragment.html'

    def dispatch(self, request, *args, **kwargs):
        if is_modal_request(request):
            self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def _back_url(self, request):
        """يعود لصفحة العمل التي فُتح منها الحذف (?next= في المودال أو ?from= في الصفحة)."""
        return (safe_redirect_target(
                    request, request.GET.get('next') or request.GET.get('from'), '')
                or reverse('training:assessment'))

    def get_test(self):
        return get_object_or_404(
            AssessmentTest.objects.filter(group__event__in=scoped_events(self.request.user)),
            pk=self.kwargs['pk'])

    def get(self, request, *args, **kwargs):
        if assessment_locked(self.get_test()):
            messages.error(request, 'لا يمكن حذف الاختبار بعد دخول الحدث مرحلة النتائج أو الاعتماد.')
            return redirect(self._back_url(request))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        test = self.get_test()
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='حذف اختبار',
            page_subtitle=f'{test.name} · {test.group.name}',
            page_icon='trash',
            message='سيتم حذف الاختبار وجميع الدرجات المسجلة عليه ولا يمكن التراجع.',
            back_url=self._back_url(self.request),
            button_label='حذف الاختبار',
            button_class='btn-danger',
        )
        return context

    def post(self, request, pk):
        test = self.get_test()
        if assessment_locked(test):
            messages.error(request, 'لا يمكن حذف الاختبار بعد دخول الحدث مرحلة النتائج أو الاعتماد.')
            return redirect(self._back_url(request))
        audit(actor=request.user, action='Delete', module='training', entity='AssessmentTest',
              entity_id=test.pk, details=test.name, request=request, severity='warning')
        group = test.group
        test.delete()
        if group.results.exists():
            calculate_group_results(group)
        messages.success(request, 'تم حذف الاختبار.')
        if is_modal_request(request):
            return JsonResponse({'ok': True, 'redirect': self._back_url(request)})
        return redirect(self._back_url(request))


def scoped_score_test(user, pk):
    """اختبار يُسمح بإدخال الدرجات واحتساب نتائجه: مسؤول تقييم بنطاقه أو منسق مكلف بمجموعته."""
    test = get_object_or_404(
        AssessmentTest.objects.select_related('group', 'group__event')
        .prefetch_related('group__nominations'),
        pk=pk,
    )
    if not results_entry_allowed(user, test.group):
        raise PermissionDenied('هذا الاختبار خارج مجموعاتك المكلف بها.')
    return test


def can_enter_results(user) -> bool:
    return user.has_any(Caps.TRAINING_ASSESSMENT, Caps.TRAINING_RESULTS_ENTER)


def score_entry_rows(test):
    """صفوف إدخال الدرجات: المرشحون المؤكدون مع درجتهم المحفوظة إن وُجدت."""
    scores = {row.employee_file_number: row for row in test.scores.all()}
    return [{'nomination': nomination, 'score': scores.get(nomination.employee_file_number)}
            for nomination in test.group.nominations.filter(status='Confirmed')]


def can_edit_scores(user, test) -> bool:
    """إدخال/احتساب الدرجات يتطلب القدرة + التكليف/النطاق معًا."""
    return (can_enter_results(user)
            and results_entry_allowed(user, test.group)
            and not assessment_locked(test))


def calculate_group_results(group):
    """تحديث نتائج المؤكدين عند حفظ الحضور أو الدرجات دون تعديل نتائج معتمدة."""
    if group.status == Statuses.CANCELLED or group.event.status == Statuses.CANCELLED:
        return
    percentages = {row['file_number']: row['percent'] for row in attendance_summary(group)}
    program = group.event.program
    tests = group.tests.filter(counts_for_result=True)
    if program.pass_method == 'Practical':
        tests = tests.filter(test_type='Practical')
    tests = [] if program.pass_method == 'Attendance' else list(tests)
    scores = {}
    attempts = AssessmentScore.objects.filter(test__in=tests, attempt_no__lte=F('test__max_attempts'))
    for row in attempts.values('test_id', 'employee_file_number').annotate(best=Max('score')).order_by():
        scores[row['test_id'], row['employee_file_number']] = row['best']
    existing = {r.employee_file_number: r for r in group.results.all()}
    for nomination in group.nominations.filter(status='Confirmed'):
        number = nomination.employee_file_number
        result = existing.get(number) or TrainingResult(
            event=group.event, group=group, employee_file_number=number)
        if result.approved:
            continue
        result.nomination = nomination
        result.employee_name = nomination.employee_name
        result.org_unit_code = nomination.org_unit_code
        result.org_unit_name = nomination.org_unit_name
        compute_result_outcome(result, group.event.program, percentages.get(number), tests, scores)


class ScoreEntryView(CapabilityRequiredMixin, View):
    """نقطة حفظ درجات الاختبار — العرض داخل قسم «الاختبارات والدرجات» في ملف تنسيق المجموعة."""

    capability = Caps.TRAINING_VIEW

    def get(self, request, pk):
        test = get_object_or_404(
            AssessmentTest.objects.select_related('group'), pk=pk)
        if not (event_in_scope(request.user, test.group.event)
                or results_entry_allowed(request.user, test.group)):
            raise PermissionDenied('هذا الاختبار خارج نطاق صلاحيتك.')
        return redirect(workspace_url(test.group, 'tests', test=test.pk))

    def post(self, request, pk):
        test = scoped_score_test(request.user, pk)
        back = (safe_redirect_target(request, request.POST.get('next'), '')
                or workspace_url(test.group, 'tests', test=test.pk))
        if not can_enter_results(request.user):
            raise PermissionDenied
        if assessment_locked(test):
            messages.error(request, 'لا يمكن تعديل الدرجات بعد دخول الحدث مرحلة النتائج أو الاعتماد.')
            return redirect(back)
        # تحقق من جميع الدرجات قبل أي كتابة — لا حفظ جزئي عند وجود خطأ لاحق.
        updates, removals = [], []
        for nomination in test.group.nominations.filter(status='Confirmed'):
            if request.POST.get(f'remove_{nomination.pk}') == 'on':
                removals.append(nomination.employee_file_number)
                continue
            raw = request.POST.get(f'score_{nomination.pk}')
            if raw in (None, ''):
                continue
            try:
                score = Decimal(raw)
            except (InvalidOperation, ValueError):
                messages.error(request, f'قيمة درجة غير صحيحة للموظف {nomination.employee_name}.')
                return redirect(back)
            if not score.is_finite() or score < 0 or score > test.max_score:
                messages.error(
                    request, f'الدرجة يجب أن تكون بين 0 و{test.max_score}: {nomination.employee_name}.')
                return redirect(back)
            updates.append((
                nomination, score.quantize(Decimal('0.01')),
                request.POST.get(f'notes_{nomination.pk}', '')[:300],
            ))
        with transaction.atomic():
            test = (AssessmentTest.objects.select_for_update()
                    .select_related('group', 'group__event').get(pk=test.pk))
            if assessment_locked(test):
                messages.error(request, 'لا يمكن تعديل الدرجات بعد دخول الحدث مرحلة النتائج أو الاعتماد.')
                return redirect(back)
            if removals:
                removed = test.scores.filter(employee_file_number__in=removals, attempt_no=1)
                audit(actor=request.user, action='ScoreRemoved', module='training',
                      entity='AssessmentTest', entity_id=test.pk, request=request,
                      details=str(list(removed.values_list('employee_file_number', 'score'))))
                removed.delete()
            for nomination, score, notes in updates:
                AssessmentScore.objects.update_or_create(
                    test=test, employee_file_number=nomination.employee_file_number, attempt_no=1,
                    defaults={'nomination': nomination, 'employee_name': nomination.employee_name,
                              'score': score, 'notes': notes},
                )
            # إعادة احتساب نتائج المجموعة فورًا — لا خطوة يدوية إضافية
            calculate_group_results(test.group)
            audit(actor=request.user, action='ScoresSaved', module='training',
                  entity='AssessmentTest', entity_id=test.pk, details=test.name, request=request)
        messages.success(request, 'تم حفظ الدرجات واحتساب النتائج.')
        return redirect(back)


class CalculateResultsView(CapabilityRequiredMixin, View):
    any_capabilities = (Caps.TRAINING_ASSESSMENT, Caps.TRAINING_RESULTS_ENTER)

    def post(self, request, pk):
        test = scoped_score_test(request.user, pk)
        back = (safe_redirect_target(request, request.POST.get('next'), '')
                or workspace_url(test.group, 'results'))
        if assessment_locked(test):
            messages.error(request, 'لا يمكن احتساب النتائج؛ الحدث مقفل في هذه المرحلة.')
            return redirect(back)
        calculate_group_results(test.group)
        audit(actor=request.user, action='ResultsCalculated', module='training', entity='AssessmentTest',
              entity_id=test.pk, details=test.name, request=request)
        messages.success(request, 'تم احتساب النتائج وفق طريقة الاجتياز المعتمدة.')
        return redirect(back)


class ResultsListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'نتائج-التدريب'
    table_export_title = 'نتائج التدريب'
    table_audit_entity = 'TrainingResult'
    table_search_fields: ClassVar[list[str]] = ['employee_file_number', 'employee_name', 'event__code', 'event__name', 'group__name']
    table_columns: ClassVar[list[Column]] = [
        Column('event', 'الحدث', filter='select', filter_field='event_id', cast='int',
               sort_field='event__name', export=lambda o: f'{o.event.code} — {o.event.name}'),
        Column('group', 'المجموعة', filter_field='group__name', sort_field='group__name',
               export=lambda o: o.group.name),
        Column('employee_name', 'الموظف', sort_field='employee_name', sub=lambda o: o.employee_file_number),
        Column('attendance_percent', 'الحضور', filter='none', align='end',
               export=lambda o: f'{o.attendance_percent}%'),
        Column('final_score', 'الدرجة', filter='none', align='end', sort_field='final_score'),
        Column('status', 'النتيجة', filter='select', sort_field='status', export=lambda o: o.status_label),
        Column('approved', 'الاعتماد', filter='select', cast='bool', sort_field='approved',
               options=[{'value': '1', 'label': 'معتمد'}, {'value': '0', 'label': 'قيد المراجعة'}],
               export=lambda o: 'معتمد' if o.approved else 'قيد المراجعة'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        queryset = active_results(TrainingResult.objects.select_related(
            'event', 'event__program', 'group'))
        user = self.request.user
        codes = scope_codes(user)
        if codes is None:
            return queryset.order_by('-created_at')
        scoped = scoped_events(user)
        if not codes:
            if not user.employee_file_number:
                return queryset.none()
            return queryset.filter(
                event__in=scoped, employee_file_number=user.employee_file_number,
            ).order_by('-created_at')
        employee_q = Q(org_unit_code__in=codes)
        if user.employee_file_number:
            employee_q |= Q(employee_file_number=user.employee_file_number)
        return queryset.filter(event__in=scoped).filter(employee_q).distinct().order_by('-created_at')

    def get_row_actions(self, obj):
        return [{'label': 'الحدث', 'icon': 'eye',
                 'url': f"{reverse('training:event_detail', args=[obj.event_id])}?tab=results"}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='النتائج والشهادات',
                       page_subtitle='مراجعة النتائج واعتمادها',
                       page_icon='award', table_quick_filters=results_sections('results'))
        return context


class ResultsApproveView(CapabilityRequiredMixin, View):
    capability = Caps.TRAINING_APPROVE

    def post(self, request):
        event_id = request.POST.get('event')
        if not event_id or not event_id.isdecimal():
            messages.error(request, 'حدد حدثًا لاعتماد نتائجه.')
            return redirect('training:results')
        with transaction.atomic():
            event = get_object_or_404(TrainingEvent.objects.select_for_update(),
                                      pk=event_id, pk__in=scoped_events(request.user))
            if event.status != Statuses.PENDING_RESULTS:
                messages.error(request, 'الحدث ليس في انتظار اعتماد النتائج.')
                return redirect('training:results')
            error = event_results_error(event)
            if error:
                messages.error(request, f'{event.code}: {error}')
                return redirect('training:results')
            approved = approve_event_results(
                event, request.user, reason='اعتماد النتائج من شاشة النتائج')
            audit(actor=request.user, action='ResultsApproved', module='training', entity='TrainingResult',
                  details=f'{len(approved)} نتيجة', request=request)
        messages.success(request, f'تم اعتماد {len(approved)} نتيجة وتسجيلها للترحيل.')
        return redirect('training:results')


class GroupWorkspaceView(CapabilityRequiredMixin, TemplateView):
    """ملف تنسيق المجموعة: شاشة واحدة تجمع الحضور والتقرير اليومي والاختبارات
    والدرجات والنتائج والشهادات — كل قسم يُبنى عند فتحه فقط."""

    capability = Caps.TRAINING_VIEW
    template_name = 'training/group_workspace.html'

    GROUP_OPS: ClassVar[set[str]] = {'withdraw-completion', 'save-readiness', 'add-issue', 'resolve-issue', 'submit-completion'}
    EXPORT_TABLES: ClassVar[set[str]] = {'tests', 'scores', 'results', 'certificates', 'attendance'}
    SECTIONS: ClassVar[tuple[tuple[str, str, str], ...]] = (
        ('overview', 'نظرة عامة', 'grid'),
        ('attendance', 'الحضور', 'usercheck'),
        ('report', 'تنفيذ اليوم', 'clipboard'),
        ('tests', 'الاختبارات والدرجات', 'cap'),
        ('evaluations', 'الاستبيانات', 'star'),
        ('results', 'النتائج', 'scale'),
        ('certificates', 'الشهادات', 'award'),
    )

    def get_group(self):
        group = get_object_or_404(
            EventGroup.objects.select_related(
                'event', 'event__program', 'center', 'hall', 'external_entity')
            .prefetch_related('coordinators__coordinator', 'days', 'nominations',
                              'trainers__trainer')
            .annotate(
                tests_total=Count('tests', distinct=True),
                valid_certificates_total=Count(
                    'certificates', filter=Q(certificates__revoked=False), distinct=True),
                trainee_eval_links_total=Count(
                    'event__evaluation_links',
                    filter=Q(event__evaluation_links__audience='Trainee'), distinct=True),
            ),
            pk=self.kwargs['pk'],
        )
        if not accessible_groups(self.request.user).filter(pk=group.pk).exists():
            raise PermissionDenied('هذه المجموعة خارج نطاق تنسيقك.')
        return group

    def get(self, request, *args, **kwargs):
        export = (request.GET.get('export') or '').lower()
        if export in {'csv', 'xlsx', 'pdf'}:
            return self._export(request, export)
        if is_modal_request(request):
            fragment = self._score_entry_fragment(request)
            if fragment is not None:
                return fragment
        return super().get(request, *args, **kwargs)

    def _score_entry_fragment(self, request):
        """جزء «درجات الاختبار» كنافذة منبثقة (?modal=1&test=) — نفس صلاحيات
        صفحة المجموعة: النطاق عبر get_group وإدخال الدرجات عبر can_enter."""
        if self._section() != 'tests':
            return None
        group = self.get_group()
        context = self._tests_context(group, request)
        if context.get('selected_test') is None:
            return None
        context.update(
            can_enter=can_enter_results(request.user)
                      and results_entry_allowed(request.user, group),
            scores_next=safe_redirect_target(
                request, request.GET.get('next', ''),
                workspace_url(group, 'tests', test=context['selected_test'].pk)),
        )
        return render(request, 'training/partials/score_entry.html', context)

    def _attendance_export(self, group, day_id):
        """كشف حضور قابل للتوقيع: كل المتدربين المؤكدين لكل يوم — المسجَّل بحالته
        وغير المسجَّل بوضوح. باراميتر day يقيّد التصدير بيوم واحد."""
        days = group.days.order_by('date')
        day = None
        if day_id and str(day_id).isdigit():
            day = days.filter(pk=int(day_id)).first()
            if day is None:
                raise PermissionDenied('يوم غير معروف.')
            days = days.filter(pk=day.pk)
        sheets = {
            sheet.day_id: {record.nomination_id: record for record in sheet.records.all()}
            for sheet in AttendanceSheet.objects.filter(group=group)
            .prefetch_related('records')
        }
        confirmed = list(group.nominations.filter(status='Confirmed')
                         .order_by('employee_name', 'employee_file_number'))
        rows = []
        for item in days:
            records = sheets.get(item.pk, {})
            for nomination in confirmed:
                record = records.get(nomination.pk)
                rows.append([
                    pdf_date(item.date),
                    nomination.employee_name,
                    nomination.employee_file_number,
                    nomination.org_unit_name,
                    record.get_status_display() if record else 'لم يُسجّل',
                    pdf_time(record.check_in) if record and record.check_in else '',
                    pdf_time(record.check_out) if record and record.check_out else '',
                    record.actual_hours if record else '',
                ])
        label = (f'كشف حضور {pdf_date(day.date)}' if day
                 else 'كشف الحضور الكامل')
        return {
            'key': 'attendance', 'heading': label,
            'headers': ['اليوم', 'المتدرب', 'رقم الملف', 'الوحدة', 'الحالة',
                        'وقت الحضور', 'وقت الانصراف', 'الساعات'],
            'rows': rows,
        }

    def _export_section(self, group, table, test_id=None, day_id=None):
        """قسم تصدير واحد مطابق لجدول التبويب — بدون عمود الإجراءات."""
        if table == 'attendance':
            return self._attendance_export(group, day_id)
        if table == 'scores':
            test = group.tests.filter(pk=test_id).first() if test_id else None
            if test is None:
                raise PermissionDenied('اختبار غير معروف.')
            return {
                'key': 'scores', 'heading': f'درجات {test.name}',
                'headers': ['رقم الملف', 'الموظف', 'الدرجة', 'النتيجة', 'ملاحظات'],
                'rows': [[row['nomination'].employee_file_number, row['nomination'].employee_name,
                          row['score'].score if row['score'] else '',
                          ('لم تُدخل' if not row['score'] else
                           'اجتاز' if row['score'].score >= test.pass_score else 'لم يجتز'),
                          row['score'].notes if row['score'] else '']
                         for row in score_entry_rows(test)],
            }
        if table == 'tests':
            return {
                'key': 'tests', 'heading': 'اختبارات المجموعة',
                'headers': ['الاختبار', 'النوع', 'التاريخ', 'العظمى', 'النجاح', 'الوزن'],
                'rows': [[test.name, test.get_test_type_display(),
                          pdf_date(test.test_date), test.max_score,
                          test.pass_score, test.weight]
                         for test in group.tests.order_by('test_date', 'name')],
            }
        if table == 'results':
            return {
                'key': 'results', 'heading': 'نتائج المتدربين',
                'headers': ['الموظف', 'رقم الملف', 'الحضور', 'الدرجة', 'النتيجة', 'الاعتماد'],
                'rows': [[row.employee_name, row.employee_file_number,
                          f'{row.attendance_percent}%', row.final_score,
                          row.status_label, 'معتمد' if row.approved else 'قيد المراجعة']
                         for row in employee_search(self.request, active_results(group.results)).order_by('employee_name')],
            }
        return {
            'key': 'certificates', 'heading': 'الشهادات الصادرة',
            'headers': ['رقم الشهادة', 'الموظف', 'رقم الملف', 'النوع', 'الإصدار', 'الحالة'],
            'rows': [[cert.code, cert.employee_name, cert.employee_file_number,
                      cert.get_type_display(), pdf_date(cert.issued_at),
                      'ملغاة' if cert.revoked else 'سارية']
                     for cert in employee_search(self.request, group.certificates.all()).order_by('-issued_at')],
        }

    def _export(self, request, export):
        group = self.get_group()
        table = (request.GET.get('table') or '').strip()
        if table not in self.EXPORT_TABLES:
            raise PermissionDenied('جدول غير معروف.')
        section = self._export_section(
            group, table, request.GET.get('test'), request.GET.get('day'))
        rows = section['rows']
        total = len(rows)
        audit(actor=request.user, action='Export', module='training',
              entity='EventGroup', entity_id=group.pk,
              details=f'{group.code} · {section["heading"]} · {export} · {total} صف',
              request=request)
        title = f'{group.name} — {section["heading"]}'
        subtitle = f'{group.event.code} · {group.event.name}'
        stamp = timezone.localtime().strftime('%Y%m%d-%H%M')
        base = f'group-{group.pk}-{table}-{stamp}'
        if export == 'pdf':
            return pdf_response(
                filename=f'{base}.pdf', title=title, subtitle=subtitle,
                wide=len(section['headers']) > 6,
                sections=[{'heading': section['heading'],
                           'table': {'headers': section['headers'], 'rows': rows}}],
                filters=[{'label': 'المجموعة', 'value': group.name}],
                record_count=total,
                report_date=timezone.localtime().strftime('%Y-%m-%d'),
                generated_by=user_display_name(request.user))
        sections = [section]
        if export == 'xlsx':
            return export_xlsx_sections(base, title, sections)
        return export_csv_sections(base, title, sections)

    @transaction.atomic
    def post(self, request, pk):
        """إجراءات الملف السريعة: تشغيل المجموعة واحتساب النتائج —
        تعيد لنفس القسم بعد التنفيذ."""
        group = self.get_group()
        event = TrainingEvent.objects.select_for_update().get(pk=group.event_id)
        group = EventGroup.objects.select_for_update().get(pk=group.pk)
        group.event = event
        action = request.POST.get('action', '')
        if action == 'calculate-results':
            return self._calculate_results(request, group)
        if action in self.GROUP_OPS:
            apply_group_ops(request, group.event, action, group=group)
            tab = request.POST.get('tab', '')
            target = tab if tab in {key for key, _, _ in self.SECTIONS} else 'overview'
            return redirect(workspace_url(group, target))
        raise PermissionDenied('إجراء غير معروف.')

    def _calculate_results(self, request, group):
        back = workspace_url(group, 'results')
        if not (can_enter_results(request.user)
                and results_entry_allowed(request.user, group)):
            raise PermissionDenied
        if assessment_locked_for_group(group):
            messages.error(request, 'نتائج المجموعة مقفلة.')
            return redirect(back)
        calculate_group_results(group)
        audit(actor=request.user, action='ResultsCalculated', module='training',
              entity='EventGroup', entity_id=group.pk, details=group.name, request=request)
        messages.success(request, 'تم احتساب نتائج المجموعة وفق طريقة الاجتياز المعتمدة.')
        return redirect(back)

    def _section(self):
        section = self.request.GET.get('tab', 'overview')
        return section if section in {key for key, _, _ in self.SECTIONS} else 'overview'

    def get_context_data(self, **kwargs):
        group = self.get_group()
        user = self.request.user
        section = self._section()
        event = group.event
        can_operate = user.has_cap(Caps.TRAINING_OPERATIONS) and not group_ops_locked(group)
        counts = self._section_counts(group, user)
        sections = [
            ('overview', 'نظرة عامة', None, 'grid'),
            ('attendance', 'اليوم التدريبي', None, 'usercheck'),
            ('results', 'الاختبارات والنتائج', counts['results'], 'scale'),
        ]
        if counts['evaluations'] is not None:
            sections.append(('evaluations', 'الاستبيانات', counts['evaluations'], 'star'))
        context = super().get_context_data(**kwargs)
        context.update(
            group=group, event=event, workspace_section=section,
            primary_section={'report': 'attendance', 'tests': 'results', 'certificates': 'results'}.get(section, section),
            workspace_sections=sections,
            page_title=f'تنسيق {group.name}',
            page_subtitle=f'{event.code} · {event.name} · {event.program.name}',
            page_icon='users',
            can_operate=can_operate,
            issue_categories=GroupIssue._meta.get_field('category').choices,
            can_manage_events=user.has_cap(Caps.TRAINING_EVENTS) and not group_ops_locked(group),
            can_approve=user.has_cap(Caps.TRAINING_APPROVE),
            can_print_certificates=can_print_certificate(user, event),
            from_url=safe_redirect_target(self.request, self.request.GET.get('from'), ''),
            can_enter=can_enter_results(user)
                      and results_entry_allowed(user, group),
        )
        request = self.request
        if section == 'overview':
            context.update(self._overview_context(group, counts))
        elif section == 'attendance':
            context.update(attendance_workspace_context(group, request.GET.get('day'), kwargs.get('attendance_post')))
            context['can_edit_attendance'] = can_operate and not context['attendance_lock']
            if kwargs.get('attendance_post'):
                context['attendance_person_values'] = next((row['values'] for row in context['attendance_rows']
                    if row['values']['nomination'] == kwargs['attendance_post'].get('nomination')), {})
        elif section == 'report':
            context.update(day_execution_state(request, group))
        elif section == 'tests':
            context.update(self._tests_context(group, request))
        elif section == 'results':
            context.update(self._results_context(group, user))
        elif section == 'evaluations':
            context.update(self._evaluations_context(group, user))
        elif section == 'certificates':
            context.update(
                certificates=employee_page(request, group.certificates.order_by('-issued_at', '-pk')),
            )
        request.breadcrumb_chain = [
            {'label': 'تنسيق التدريب', 'url': reverse('training:operations')},
            {'label': f'تنسيق {group.name}'},
        ]
        return context

    def _section_counts(self, group, user):
        """عدّادات شارات التبويبات — اختبارات/شهادات/روابط من تخصيصات المجموعة،
        والنتائج المعلّقة باستعلام واحد يُعاد استخدامه في النظرة العامة."""
        return {
            'tests': group.tests_total,
            'results': active_results(group.results.filter(approved=False)).count(),
            'certificates': group.valid_certificates_total,
            'evaluations': (group.trainee_eval_links_total
                            if user.has_any(Caps.TRAINING_OPERATIONS,
                                            Caps.TRAINING_ASSESSMENT) else None),
        }

    def _overview_context(self, group, counts):
        report = GroupCompletionReport.objects.filter(group=group).first()
        return {
            'issues': group.issues.order_by('-created_at')[:5],
            'completion_stale': report and any(
                getattr(report, key) != value for key, value in group_completion_metrics(group).items()),
            'readiness': GroupReadiness.objects.filter(group=group).first(),
            'completion': report,
            'open_issues': GroupIssue.objects.filter(group=group, status='Open').count(),
            'confirmed_count': group.nominations.filter(status='Confirmed').count(),
            'pending_results': counts.get('results', 0),
            'issued_certs': counts.get('certificates', 0),
            'attendance_avg': active_results(group.results).aggregate(
                avg=Avg('attendance_percent'))['avg'],
        }

    def _tests_context(self, group, request):
        tests = list(group.tests.select_related('group__event').order_by('test_date', 'name'))
        selected = None
        test_id = request.GET.get('test', '')
        if test_id.isdigit():
            selected = next((t for t in tests if t.pk == int(test_id)), None)
        context = {'tests': tests, 'selected_test': selected}
        if selected is not None:
            context.update(
                rows=score_entry_rows(selected),
                test_locked=assessment_locked(selected),
            )
        return context

    def _evaluations_context(self, group, user):
        """استبيانات الحدث الورقية (جمهور المتدرب) مع عدّادات استمارات هذه المجموعة."""
        if not user.has_any(Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT):
            return {'eval_links': []}
        links = list(EventEvaluationLink.objects.filter(
            event=group.event, audience='Trainee',
        ).select_related('template').order_by('template__name'))
        counts = {}
        for row in (EvaluationPaperForm.objects
                    .filter(link__in=links, group=group)
                    .values('link_id', 'status').annotate(n=Count('id'))):
            counts.setdefault(row['link_id'], {})[row['status']] = row['n']
        for link in links:
            link.form_counts = counts.get(link.pk, {})
        return {'eval_links': links}

    def _results_context(self, group, user):
        can_calculate = (can_enter_results(user)
                         and results_entry_allowed(user, group)
                         and not assessment_locked_for_group(group))
        active = active_results(group.results)
        missing_results = 0
        if group.status != Statuses.CANCELLED:
            missing_results = group.nominations.filter(status='Confirmed').exclude(
                employee_file_number__in=active.values('employee_file_number')).count()
        return {
            'results': employee_page(self.request, active.select_related('certificate').order_by('employee_name', 'pk')),
            'can_calculate': can_calculate,
            # مؤكدون بلا نتيجة — يحدث عند تأكيد ترشيح بعد آخر احتساب
            'missing_results': missing_results,
        }


def sync_pending_certificate(certificate):
    logs = SapTransferLog.objects.select_for_update().filter(
        source='Result', source_id=certificate.result_id, status__in=['Pending', 'Failed'])
    for log in logs:
        log.payload = {**log.payload, 'certificate': '' if certificate.revoked else certificate.type}
        log.save(update_fields=['payload'])


class CertificateIssueView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_APPROVE
    any_capabilities = (Caps.TRAINING_EVENTS,)
    template_name = 'training/certificate_issue.html'
    fragment_template = 'training/partials/confirm_action_fragment.html'

    def dispatch(self, request, *args, **kwargs):
        if is_modal_request(request):
            self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def get_group(self):
        group = get_object_or_404(
            EventGroup.objects.select_related('event', 'event__program', 'hall', 'center'),
            pk=self.kwargs['pk'],
        )
        if not event_in_scope(self.request.user, group.event):
            raise PermissionDenied('هذه المجموعة خارج نطاق صلاحيتك التنظيمية.')
        return group

    def eligible_results(self, group):
        if group.status == Statuses.CANCELLED:
            return []
        results = active_results(group.results.filter(approved=True))
        return [
            result for result in results
            if result_certificate_type(result, group.event.program)
        ]

    def get_context_data(self, **kwargs):
        group = self.get_group()
        eligible = self.eligible_results(group)
        existing = dict(group.certificates.values_list('result_id', 'revoked'))
        active = {key for key, revoked in existing.items() if not revoked}
        context = super().get_context_data(**kwargs)
        pending_count = sum(result.pk not in existing for result in eligible)
        reissue = self.request.GET.get('reissue')
        if reissue:
            certificate = get_object_or_404(group.certificates.filter(revoked=True),
                                            pk=reissue if reissue.isdecimal() else 0)
            context['reissue'] = certificate
            pending_count = int(any(r.pk == certificate.result_id for r in eligible))
            message = f'إعادة إصدار شهادة {certificate.employee_name} برقم جديد. سبب الإلغاء السابق: {certificate.revoke_reason}'
        else:
            message = 'سيتم إصدار الشهادات الجديدة فقط. إعادة إصدار الملغاة تتم لكل شهادة على حدة.'
        hours = certificate_hours(group)
        if hours:
            message = f'مدة الدورة على الشهادة {hours} ساعة. {message}'
        else:
            message = 'حدّد إجمالي ساعات البرنامج أو أكمل جدول المجموعة قبل الإصدار.'
        if is_modal_request(self.request):
            message = (f'{len(eligible)} نتيجة مؤهلة · {pending_count} بانتظار الإصدار · '
                       f'{len(active)} شهادة سارية. {message}')
        context.update(
            group=group,
            eligible_count=len(eligible),
            pending_count=pending_count,
            existing_count=len(active),
            page_title='إصدار شهادات المجموعة',
            page_subtitle=f'{group.event.code} · {group.name}',
            page_icon='award',
            message=message,
            button_label='إعادة إصدار الشهادة' if reissue else 'إصدار الشهادات', button_class='btn-primary',
            back_url=self.event_certificates_url(group),
        )
        return context

    @staticmethod
    def event_certificates_url(group):
        return f"{reverse('training:event_detail', args=[group.event_id])}?tab=results&section=certificates"

    @transaction.atomic
    def post(self, request, pk):
        group = self.get_group()
        group.event = TrainingEvent.objects.select_for_update().get(pk=group.event_id)
        eligible = self.eligible_results(group)
        reissue = request.GET.get('reissue')
        if reissue:
            certificate = get_object_or_404(group.certificates.select_for_update(), revoked=True,
                                            pk=reissue if reissue.isdecimal() else 0)
            reason = request.POST.get('reason', '').strip()
            if not reason or len(reason) > 400:
                messages.error(request, 'اذكر سبب إعادة الإصدار في حدود 400 حرف.')
                return modal_done(request, self.event_certificates_url(group))
            eligible = [r for r in eligible if r.pk == certificate.result_id]
        if not eligible:
            messages.error(request, 'لا توجد نتائج معتمدة مؤهلة لإصدار شهادات لها.')
            return modal_done(request, self.event_certificates_url(group))
        hours = certificate_hours(group)
        if hours <= 0:
            messages.error(request, 'حدّد إجمالي ساعات البرنامج أو أكمل جدول المجموعة قبل الإصدار.')
            return modal_done(request, self.event_certificates_url(group))
        issued = 0
        for result in eligible:
            defaults = certificate_defaults(result, group, hours)
            certificate, created = Certificate.objects.get_or_create(result=result, defaults=defaults)
            if not created and not reissue:
                continue
            if certificate.revoked:
                code = 'CERT-' + uuid4().hex.upper()
                audit(actor=request.user, action='Reissue', module='training', entity='Certificate',
                      entity_id=certificate.pk, request=request,
                      details=f'{certificate.code} ← {code} · {reason} · الإلغاء السابق: '
                              f'{certificate.revoked_by} · {certificate.revoked_at} · {certificate.revoke_reason}')
                defaults.update(code=code, qr_payload=f'/training/certificates/verify/?code={code}')
                for name, value in defaults.items():
                    setattr(certificate, name, value)
                certificate.revoked = False
                certificate.revoke_reason = ''
                certificate.revoked_by = ''
                certificate.revoked_at = None
                certificate.issued_at = timezone.now()
                certificate.save()
            sync_pending_certificate(certificate)
            issued += 1
        audit(actor=request.user, action='Issue', module='training', entity='Certificate',
              entity_id=group.pk, details=f'{group.event.code} · {group.name} · {issued} شهادة',
              request=request)
        messages.success(request, f'تم إصدار {issued} شهادة للمجموعة {group.name}.'
                         if issued else 'لا توجد شهادات جديدة للإصدار.')
        return modal_done(request, self.event_certificates_url(group))
