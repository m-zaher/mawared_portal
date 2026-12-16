"""بناء صفوف تقارير التدريب من قاعدة البيانات حسب النوع والفلاتر المطبقة."""

from __future__ import annotations

from datetime import date, datetime
from calendar import monthrange
from decimal import Decimal
from itertools import groupby

from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Sum
from django.utils.dateparse import parse_date, parse_datetime

from accounts.models import Employee, OrgUnit
from core.models import Governorate

from .access import hall_schedule_events, scope_codes, scoped_events
from .models import (
    AssessmentScore, AttendanceRecord, Certificate, CenterEquipment, Contract,
    ContractProgram, EvaluationResponse, EvaluationTemplate, EventCost,
    EventGroup, EventSession, EventTargetUnit, ExternalEntity, ExternalEntityType, GroupEquipment,
    GroupIssue, GroupMaterial, GroupTrainer, GroupCoordinator, Hall, HallBooking, IndividualTrainingRequest,
    JobTitle, NeedsSurveyCycle, Nomination, NominationApology, NominationDelegation,
    RewardStatement, RewardStatementLine, SapTransferLog, Statuses, TrainingCategory, TrainingCenter,
    TrainingEvent, TrainingNeed, TrainingPlan, TrainingPlanItem, TrainingProgram, TrainingResult,
    Trainer, EquipmentType,
)

from .report_catalog import BOOKING_TYPES, MONTHS, definition, EVALUATION_TYPES, NOMINATION_STATUSES, RESULT_STATUSES, TRAINING_SOURCES

DETAIL_LIMIT = 3000

REASON_LABELS = {
    'Health': 'ظروف صحية', 'Work': 'ظروف عمل', 'Travel': 'سفر',
    'Personal': 'ظروف شخصية', 'Other': 'أخرى',
}
NEED_LINKED_STATUSES = {
    Statuses.NEED_CONVERTED, Statuses.NEED_PLANNED_EXECUTION, Statuses.NEED_EXECUTED,
}
NEED_APPROVED_STATUSES = {Statuses.APPROVED} | NEED_LINKED_STATUSES


class ReportFilters:
    def __init__(self, params):
        self._values = {}
        for key, value in params.items():
            text = value if isinstance(value, str) else str(value)
            if text.strip():
                self._values[key] = text.strip()

    def has(self, key):
        return key in self._values

    def text(self, key):
        return self._values.get(key)

    def number(self, key):
        try:
            return int(self._values[key])
        except (KeyError, TypeError, ValueError):
            return None

    def day(self, key):
        raw = self._values.get(key)
        if not raw:
            return None
        try:
            parsed = parse_date(raw) or parse_datetime(raw)
            return parsed.date() if isinstance(parsed, datetime) else parsed
        except ValueError:
            return None

    def validate(self, report):
        for field in report['filters']:
            key = field['key']
            if not self.has(key):
                continue
            if field['type'] == 'date' and self.day(key) is None:
                return f"أدخل تاريخًا صحيحًا في {field['label']}."
            if key.endswith('Id') or key in ('year', 'month'):
                number = self.number(key)
                upper = 12 if key == 'month' else 9999 if key == 'year' else 2147483647
                if number is None or not 1 <= number <= upper:
                    return f"أدخل قيمة صحيحة في {field['label']}."
            if field.get('options') and self.text(key) not in {str(option['value']) for option in field['options']}:
                return f"اختر قيمة متاحة في {field['label']}."
        if self.day('from') and self.day('to') and self.day('from') > self.day('to'):
            return 'تاريخ البداية يجب ألا يتجاوز تاريخ النهاية.'
        return ''

    def moment(self, key):
        raw = self._values.get(key)
        if not raw:
            return None
        value = parse_datetime(raw)
        if value is None:
            parsed = parse_date(raw)
            return datetime.combine(parsed, datetime.min.time()) if parsed else None
        return value


def _row(*cells):
    return dict(cells)


def _display(obj, field):
    getter = getattr(obj, f'get_{field}_display', None)
    return getter() if getter else getattr(obj, field, None)


def _scope_filter(queryset, field, scope):
    if scope is None:
        return queryset
    if not scope:
        return queryset.none()
    return queryset.filter(**{f'{field}__in': scope})


def _ratio(part, total):
    return round(part * 100 / total, 1) if total else None


def _average(values):
    numbers = [float(value) for value in values if value is not None]
    return round(sum(numbers) / len(numbers), 1) if numbers else None


# ------------------------------------------------------------------ options

def _source_map(source, user, scope):
    source = (source or '').lower()
    if source == 'programs':
        return {str(pk): name for pk, name in TrainingProgram.objects.values_list('id', 'name')}
    if source == 'categories':
        return {str(pk): name for pk, name in TrainingCategory.objects.values_list('id', 'name')}
    if source == 'centers':
        return {str(pk): name for pk, name in TrainingCenter.objects.values_list('id', 'name')}
    if source == 'orgunits':
        queryset = _scope_filter(OrgUnit.objects.all(), 'code', scope) if scope is not None else OrgUnit.objects.all()
        return dict(queryset.order_by('name').values_list('code', 'name'))
    if source == 'events':
        rows = scoped_events(user).select_related('program').order_by('code')
        return {
            str(event.id): f'{event.code} - {event.program.name}' if event.program else event.code
            for event in rows
        }
    if source == 'trainers':
        queryset = _scope_filter(Trainer.objects.all(), 'org_unit_code', scope)
        return {str(pk): name for pk, name in queryset.order_by('full_name').values_list('id', 'full_name')}
    if source == 'halls':
        return {str(pk): name for pk, name in Hall.objects.values_list('id', 'name')}
    if source == 'providers':
        return {str(pk): name for pk, name in ExternalEntity.objects.values_list('id', 'name')}
    if source == 'plans':
        queryset = TrainingPlan.objects.all()
        if scope is not None:
            queryset = queryset.filter(items__units__code__in=scope).distinct() if scope else queryset.none()
        return {str(pk): name for pk, name in queryset.order_by('-year').values_list('id', 'name')}
    if source == 'equipmenttypes':
        return {str(pk): name for pk, name in EquipmentType.objects.values_list('id', 'name')}
    if source == 'entitytypes':
        return {
            str(pk): name for pk, name in
            ExternalEntityType.objects.filter(is_active=True).order_by('name').values_list('id', 'name')
        }
    if source == 'years':
        years = set(TrainingPlan.objects.values_list('year', flat=True))
        years.update(TrainingEvent.objects.exclude(start_date=None).values_list('start_date__year', flat=True))
        return {str(year): str(year) for year in sorted(y for y in years if y)}
    if source == 'cycles':
        return {str(pk): name for pk, name in NeedsSurveyCycle.objects.order_by('-target_year').values_list('id', 'name')}
    if source == 'governorates':
        return {str(pk): name for pk, name in Governorate.objects.order_by('name').values_list('id', 'name')}
    if source == 'contracts':
        queryset = Contract.objects.select_related('external_entity').order_by('-assignment_date')
        return {
            str(contract.id): f'{contract.contract_no} - {contract.external_entity.name}' if contract.external_entity else contract.contract_no
            for contract in queryset
        }
    if source == 'jobtitles':
        return {str(pk): name for pk, name in JobTitle.objects.filter(is_active=True).order_by('name').values_list('id', 'name')}
    if source == 'groups':
        queryset = EventGroup.objects.select_related('event').filter(event__in=scoped_events(user)).order_by('name')
        return {str(pk): f'{name} ({code})' for pk, name, code in queryset.values_list('id', 'name', 'event__code')}
    if source == 'templates':
        return {str(pk): name for pk, name in EvaluationTemplate.objects.order_by('name').values_list('id', 'name')}
    return {}


def filter_choices(report, user, filters=None):
    """يرجع تعريف كل فلتر مع خياراته الجاهزة للعرض في النموذج."""
    scope = scope_codes(user)
    resolved = []
    for item in report['filters']:
        current = dict(item)
        if item.get('source'):
            options = _source_map(item['source'], user, scope)
            if item['source'] == 'groups' and filters and filters.number('eventId'):
                allowed = set(str(pk) for pk in EventGroup.objects.filter(
                    event_id=filters.number('eventId')).values_list('pk', flat=True))
                options = {key: value for key, value in options.items() if key in allowed}
            current['options'] = [{'value': value, 'label': label} for value, label in options.items()]
        resolved.append(current)
    return resolved


def resolve_filters(report, filters, user):
    """يحول قيم الفلاتر المطبقة إلى تسميات عربية للعرض والتصدير."""
    scope = scope_codes(user)
    resolved = []
    for item in report['filters']:
        if not filters.has(item['key']):
            continue
        raw = filters.text(item['key'])
        if item['type'] == 'date':
            parsed = filters.day(item['key'])
            display = parsed.strftime('%Y-%m-%d') if parsed else raw
        elif item.get('options'):
            labels = {option['value']: option['label'] for option in item['options']}
            display = labels.get(raw, raw)
        elif item.get('source'):
            display = _source_map(item['source'], user, scope).get(raw, raw)
        else:
            display = raw
        resolved.append({'label': item['label'], 'value': display})
    return resolved


# ------------------------------------------------------------------ builder

def build(user, kind, filters):
    kind = (kind or '').strip().lower()
    if definition(kind) is None:
        return None
    scope = scope_codes(user)
    events = lambda: scoped_events(user)
    builder = _BUILDERS.get(kind)
    return builder(filters, user, scope, events) if builder else []


def _build_needs(filters, user, scope, events):
    queryset = _scope_filter(TrainingNeed.objects.select_related('category'), 'org_unit_code', scope)
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.number('categoryId'):
        queryset = queryset.filter(category_id=filters.number('categoryId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('priority'):
        queryset = queryset.filter(priority=filters.text('priority'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    rows = []
    for need in queryset.order_by('-created_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', need.code), ('العنوان', need.title), ('الجهة التنظيمية', need.org_unit_name),
            ('التصنيف', need.category.name if need.category else None),
            ('المصدر', _display(need, 'source')), ('الأولوية', _display(need, 'priority')),
            ('عدد المستهدفين', need.target_count), ('الحالة', _display(need, 'status')),
            ('تاريخ الإنشاء', need.created_at),
        ))
    return rows


def _build_needs_summary(filters, user, scope, events):
    queryset = _scope_filter(TrainingNeed.objects.all(), 'org_unit_code', scope)
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    grouped = {}
    for need in queryset[:DETAIL_LIMIT]:
        key = need.org_unit_name or 'غير محدد'
        grouped.setdefault(key, []).append(need)
    rows = []
    for unit, items in grouped.items():
        rows.append(_row(
            ('الوحدة التنظيمية', unit), ('عدد الاحتياجات', len(items)),
            ('إجمالي المستهدفين', sum(item.target_count for item in items)),
            ('أولوية مرتفعة', sum(1 for item in items if item.priority == 'High')),
            ('بانتظار اعتماد الجهة', sum(1 for item in items if item.status == Statuses.NEED_SENT)),
            ('قيد مراجعة التدريب', sum(1 for item in items if item.status == Statuses.NEED_PENDING_REVIEW)),
            ('استفسار قائم', sum(1 for item in items if item.status == Statuses.NEED_INQUIRY)),
            ('معتمدة', sum(1 for item in items if item.status in NEED_APPROVED_STATUSES)),
            ('مرتبطة بخطة', sum(1 for item in items if item.status in NEED_LINKED_STATUSES)),
            ('مخطط للتنفيذ', sum(1 for item in items if item.status == Statuses.NEED_PLANNED_EXECUTION)),
            ('تم التنفيذ', sum(1 for item in items if item.status == Statuses.NEED_EXECUTED)),
        ))
    rows.sort(key=lambda row: row['عدد الاحتياجات'], reverse=True)
    return rows


def _build_needs_planning(filters, user, scope, events):
    queryset = _scope_filter(
        TrainingNeed.objects.select_related('cycle', 'category', 'proposed_program').prefetch_related('plan_links'),
        'org_unit_code', scope,
    )
    if filters.number('cycleId'):
        queryset = queryset.filter(cycle_id=filters.number('cycleId'))
    if filters.number('year'):
        queryset = queryset.filter(cycle__target_year=filters.number('year'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.number('categoryId'):
        queryset = queryset.filter(category_id=filters.number('categoryId'))
    if filters.number('programId'):
        queryset = queryset.filter(proposed_program_id=filters.number('programId'))
    if filters.has('priority'):
        queryset = queryset.filter(priority=filters.text('priority'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    for need in queryset.order_by('-cycle__target_year', '-created_at')[:DETAIL_LIMIT]:
        approved = need.allocation_cap if need.status in NEED_APPROVED_STATUSES else 0
        if need.planned_count is not None:
            planned = need.planned_count
        else:
            planned = sum(link.allocated_count or 0 for link in need.plan_links.all())
        remaining = max(0, need.target_count - planned)
        program = need.proposed_program
        rows.append(_row(
            ('عملية الحصر', need.cycle.name), ('السنة', need.cycle.target_year),
            ('الكود', need.code), ('الاحتياج', need.title),
            ('الوحدة التنظيمية', need.org_unit_name),
            ('التصنيف', need.category.name if need.category else None),
            ('البرنامج المخصص', program.name if program else None),
            ('الأولوية', _display(need, 'priority')),
            ('العدد المطلوب', need.target_count), ('العدد المعتمد', approved),
            ('المدرج بالخطة', planned), ('المتبقي دون تخطيط', remaining),
            ('حالة التخطيط', _display(need, 'status')),
        ))
    return rows


def _build_plans(filters, user, scope, events):
    queryset = TrainingPlan.objects.prefetch_related('items')
    if scope is not None:
        queryset = queryset.filter(items__units__code__in=scope).distinct() if scope else queryset.none()
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    rows = []
    for plan in queryset.order_by('-year')[:500]:
        rows.append(_row(
            ('الكود', plan.code), ('الخطة', plan.name), ('السنة', plan.year),
            ('البداية', plan.start_date), ('النهاية', plan.end_date),
            ('عدد البنود', len(plan.items.all())), ('الميزانية التقديرية', plan.estimated_budget),
            ('الحالة', _display(plan, 'status')),
        ))
    return rows


def _build_plan_items(filters, user, scope, events):
    queryset = TrainingPlanItem.objects.select_related(
        'plan', 'program', 'program__category', 'initiative_settings',
    ).prefetch_related('jobs', 'units', 'need_links__need')
    if scope is not None:
        queryset = queryset.filter(units__code__in=scope).distinct() if scope else queryset.none()
    if filters.number('year'):
        queryset = queryset.filter(plan__year=filters.number('year'))
    if filters.number('planId'):
        queryset = queryset.filter(plan_id=filters.number('planId'))
    if filters.has('version'):
        queryset = queryset.filter(plan__version_no=filters.number('version'))
    if filters.number('categoryId'):
        queryset = queryset.filter(program__category_id=filters.number('categoryId'))
    if filters.has('deliveryType'):
        delivery_type = filters.text('deliveryType')
        queryset = queryset.filter(
            Q(source_type='CentralInitiative', initiative_settings__delivery_type=delivery_type)
            | (Q(source_type='Need') & Q(program__allowed_delivery_type=delivery_type))
            | (Q(source_type='Need') & Q(program__allowed_delivery_type='Both')
               if delivery_type == 'Internal' else Q(pk__in=[]))
        )
    items = list(queryset.order_by('-plan__year', 'plan_id', 'id')[:DETAIL_LIMIT])
    execution = TrainingPlanItem.execution_metrics(items)
    rows = []
    for item in items:
        rows.append(_row(
            ('الخطة', item.plan.name), ('السنة', item.plan.year), ('الإصدار', item.plan.version_no),
            ('البرنامج', item.program.name if item.program else item.title),
            ('التصنيف', item.program.category.name if item.program and item.program.category else None),
            ('نوع التنفيذ', (
                'يحدد عند التنفيذ'
                if (item.source_type == 'Need' and item.program
                    and item.program.allowed_delivery_type == 'Both')
                else _display(item, 'delivery_type')
            )),
            ('الفئات المستهدفة', '، '.join(job.name for job in item.jobs.all()) or None),
            ('الوحدات المستهدفة', '، '.join(unit.name for unit in item.units.all()) or None),
            ('العدد المستهدف', item.target_count),
            ('عدد المجموعات', (
                execution[item.pk]['groups']
                if item.source_type == 'Need' else item.groups_count
            )),
            ('الفترة من', item.period_from), ('الفترة إلى', item.period_to),
            ('التكلفة التقديرية', item.estimated_cost), ('الحالة', _display(item, 'status')),
        ))
    return rows


def _build_plan_execution(filters, user, scope, events):
    queryset = TrainingPlanItem.objects.select_related('plan', 'program')
    if scope is not None:
        queryset = queryset.filter(units__code__in=scope).distinct() if scope else queryset.none()
    if filters.number('year'):
        queryset = queryset.filter(plan__year=filters.number('year'))
    if filters.number('planId'):
        queryset = queryset.filter(plan_id=filters.number('planId'))
    if filters.number('programId'):
        queryset = queryset.filter(program_id=filters.number('programId'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(units__code=filters.text('orgUnitCode'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(period_from__gte=start)
    if end:
        queryset = queryset.filter(period_to__lte=end)
    items = list(queryset.order_by('-plan__year', 'plan_id', 'id')[:DETAIL_LIMIT])
    item_ids = [item.id for item in items]
    event_rows = list(
        TrainingEvent.objects.filter(plan_item_id__in=item_ids).exclude(status=Statuses.CANCELLED)
        .values_list('id', 'plan_item_id', 'target_count')
    )
    metrics = TrainingPlanItem.execution_metrics(items)
    event_ids = [event_id for event_id, _, _ in event_rows]
    confirmed = {
        row['event_id']: row['total']
        for row in Nomination.objects.filter(event_id__in=event_ids, status='Confirmed')
        .values('event_id').annotate(total=Count('id'))
    }
    planned = {}
    by_item = {}
    for event_id, item_id, target in event_rows:
        by_item.setdefault(item_id, []).append(event_id)
        planned[item_id] = planned.get(item_id, 0) + target
    rows = []
    for item in items:
        ids = by_item.get(item.id, [])
        stats = metrics[item.id]
        completed = stats['completed']
        remaining = max(0, item.target_count - completed)
        rows.append(_row(
            ('الخطة', item.plan.name), ('السنة', item.plan.year),
            ('البرنامج', item.program.name if item.program else item.title),
            ('الفترة من', item.period_from), ('الفترة إلى', item.period_to),
            ('المستهدف', item.target_count), ('المخطط للتنفيذ', planned.get(item.id, 0)),
            ('المرشحون', sum(confirmed.get(event_id, 0) for event_id in ids)),
            ('المستكملون', completed), ('المجتازون', stats['passed']),
            ('المتبقي', remaining), ('نسبة تحقيق المستهدف', _ratio(completed, item.target_count)),
            ('التكلفة التقديرية', item.estimated_cost), ('التكلفة الفعلية', stats['actual']),
            ('الحالة', _display(item, 'status')),
        ))
    return rows


def _build_programs(filters, user, scope, events):
    queryset = TrainingProgram.objects.select_related('category')
    if filters.number('categoryId'):
        queryset = queryset.filter(category_id=filters.number('categoryId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('deliveryType'):
        queryset = queryset.filter(allowed_delivery_type=filters.text('deliveryType'))
    rows = []
    for program in queryset.order_by('name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', program.code), ('البرنامج', program.name),
            ('التصنيف', program.category.name if program.category else None),
            ('نوع التدريب', _display(program, 'allowed_delivery_type')),
            ('أيام مقترحة', program.suggested_days), ('ساعات مقترحة', program.suggested_hours),
            ('السعة الموصى بها', program.recommended_capacity), ('الحالة', _display(program, 'status')),
        ))
    return rows


def _event_queryset(filters, user):
    queryset = scoped_events(user).select_related('program', 'program__category').prefetch_related('groups')
    if filters.number('programId'):
        queryset = queryset.filter(program_id=filters.number('programId'))
    if filters.number('categoryId'):
        queryset = queryset.filter(program__category_id=filters.number('categoryId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('deliveryType'):
        queryset = queryset.filter(delivery_type=filters.text('deliveryType'))
    if filters.has('deliveryMode'):
        queryset = queryset.filter(delivery_mode=filters.text('deliveryMode'))
    if filters.has('source'):
        queryset = queryset.filter(source=filters.text('source'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    return queryset


def _build_events(filters, user, scope, events):
    rows = []
    for event in _event_queryset(filters, user).order_by('-start_date')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', event.code), ('الحدث', event.name),
            ('البرنامج', event.program.name if event.program else None),
            ('التصنيف', event.program.category.name if event.program and event.program.category else None),
            ('نوع التدريب', _display(event, 'delivery_type')),
            ('نمط التدريب', _display(event, 'delivery_mode')),
            ('المصدر', _display(event, 'source')),
            ('البداية', event.start_date), ('النهاية', event.end_date),
            ('المستهدف', event.target_count), ('عدد المجموعات', len(event.groups.all())),
            ('الحالة', _display(event, 'status')),
        ))
    return rows


def _build_events_summary(filters, user, scope, events):
    queryset = scoped_events(user)
    if filters.number('programId'):
        queryset = queryset.filter(program_id=filters.number('programId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    grouped = {}
    for event in queryset[:DETAIL_LIMIT]:
        grouped.setdefault(event.status or 'غير محدد', []).append(event)
    rows = []
    for items in grouped.values():
        rows.append(_row(
            ('الحالة', _display(items[0], 'status')),
            ('عدد الأحداث', len(items)),
            ('إجمالي المستهدف', sum(item.target_count for item in items)),
        ))
    rows.sort(key=lambda row: row['عدد الأحداث'], reverse=True)
    return rows


def _build_event_targets(filters, user, scope, events):
    queryset = _scope_filter(
        EventTargetUnit.objects.select_related('event', 'event__program'), 'org_unit_code', scope,
    )
    queryset = queryset.filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    rows = []
    for target in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', target.event.code), ('البرنامج', target.event.program.name if target.event.program else None),
            ('الوحدة التنظيمية', target.org_unit_name),
            ('يشمل الوحدات الفرعية', target.include_sub_units),
            ('العدد المطلوب', target.required_count),
            ('آخر موعد للترشيح', target.last_nomination_date),
        ))
    return rows


def _build_assignment_orders(filters, user, scope, events):
    queryset = ContractProgram.objects.select_related('contract', 'contract__external_entity', 'program')
    if scope is not None:
        queryset = queryset.filter(contract__groups__event__in=scoped_events(user)).distinct() if scope else queryset.none()
    if filters.number('providerId'):
        queryset = queryset.filter(contract__external_entity_id=filters.number('providerId'))
    if filters.number('contractId'):
        queryset = queryset.filter(contract_id=filters.number('contractId'))
    if filters.number('programId'):
        queryset = queryset.filter(program_id=filters.number('programId'))
    if filters.has('status'):
        queryset = queryset.filter(contract__status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(contract__start_date__gte=start)
    if end:
        queryset = queryset.filter(contract__end_date__lte=end)
    lines = list(queryset.order_by('-contract__assignment_date', 'contract_id', 'id')[:DETAIL_LIMIT])
    contract_ids = {line.contract_id for line in lines}
    group_rows = list(EventGroup.objects.filter(contract_id__in=contract_ids).values_list(
        'id', 'contract_id', 'event__program_id', 'event__code'))
    groups_by_pair = {}
    group_ids = []
    for gid, cid, pid, code in group_rows:
        groups_by_pair.setdefault((cid, pid), []).append((gid, code))
        group_ids.append(gid)
    confirmed = {
        row['group_id']: row['total']
        for row in Nomination.objects.filter(group_id__in=group_ids, status='Confirmed')
        .values('group_id').annotate(total=Count('id'))
    }
    executed = {
        row['group_id']: row['total']
        for row in TrainingResult.objects.filter(group_id__in=group_ids, approved=True)
        .values('group_id').annotate(total=Count('id'))
    }
    rows = []
    for line in lines:
        contract = line.contract
        pairs = groups_by_pair.get((contract.id, line.program_id), [])
        used = sum(confirmed.get(gid, 0) for gid, _ in pairs)
        done = sum(executed.get(gid, 0) for gid, _ in pairs)
        codes = sorted({code for _, code in pairs if code})
        rows.append(_row(
            ('رقم أمر الإسناد', contract.contract_no),
            ('الجهة المنفذة', contract.external_entity.name if contract.external_entity else None),
            ('البرنامج', line.program.name),
            ('المقاعد المتعاقد عليها', line.contracted_count),
            ('المجموعات المتعاقد عليها', line.groups_count),
            ('المقاعد المستخدمة', used), ('المقاعد المنفذة', done),
            ('المقاعد المتبقية', max(0, line.contracted_count - used)),
            ('الأحداث المرتبطة', '، '.join(codes) or None),
            ('تاريخ الإسناد', contract.assignment_date),
            ('من', contract.start_date), ('إلى', contract.end_date),
            ('الحالة', _display(contract, 'status')),
        ))
    return rows


def _build_events_nominations(filters, user, scope, events):
    queryset = EventGroup.objects.select_related(
        'event', 'event__program', 'center', 'external_entity').filter(event__in=scoped_events(user))
    if filters.number('programId'):
        queryset = queryset.filter(event__program_id=filters.number('programId'))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.number('centerId'):
        queryset = queryset.filter(center_id=filters.number('centerId'))
    if filters.number('providerId'):
        queryset = queryset.filter(external_entity_id=filters.number('providerId'))
    if filters.has('status'):
        queryset = queryset.filter(event__status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    groups = list(queryset.order_by('-start_date', 'name')[:DETAIL_LIMIT])
    group_ids = [group.id for group in groups]
    event_ids = {group.event_id for group in groups}
    unit_code = filters.text('orgUnitCode') if filters.has('orgUnitCode') else None
    nomination_status = filters.text('nominationStatus') if filters.has('nominationStatus') else None
    nom_queryset = Nomination.objects.filter(group_id__in=group_ids)
    if unit_code:
        nom_queryset = nom_queryset.filter(org_unit_code=unit_code)
    noms_by_group = {}
    for nom in nom_queryset.values('group_id', 'status', 'is_waitlist'):
        noms_by_group.setdefault(nom['group_id'], []).append(nom)
    target_queryset = EventTargetUnit.objects.filter(event_id__in=event_ids)
    if unit_code:
        target_queryset = target_queryset.filter(org_unit_code=unit_code)
    allocated = {
        row['event_id']: row['total']
        for row in target_queryset.values('event_id').annotate(total=Sum('required_count'))
    }
    unit_label = 'جميع الوحدات'
    if unit_code:
        unit_label = OrgUnit.objects.filter(code=unit_code).values_list('name', flat=True).first() or unit_code
    rows = []
    for group in groups:
        noms = noms_by_group.get(group.id, [])
        if nomination_status and not any(nom['status'] == nomination_status for nom in noms):
            continue
        confirmed = sum(1 for nom in noms if nom['status'] == 'Confirmed')
        waitlist = sum(1 for nom in noms if nom['is_waitlist'] or nom['status'] == 'Waitlist')
        place = group.center.name if group.center else (group.external_entity.name if group.external_entity else None)
        rows.append(_row(
            ('الحدث', group.event.code),
            ('البرنامج', group.event.program.name if group.event.program else None),
            ('المجموعة', group.name), ('البداية', group.start_date), ('النهاية', group.end_date),
            ('مكان التنفيذ', place), ('حالة الحدث', _display(group.event, 'status')),
            ('حالة المجموعة', _display(group, 'status')),
            ('السعة', group.capacity), ('المقاعد المخصصة', allocated.get(group.event_id, 0)),
            ('المرشحون', len(noms)), ('المؤكدون', confirmed), ('قائمة الانتظار', waitlist),
            ('المقاعد المتبقية', max(0, group.capacity - confirmed)),
            ('الوحدة التنظيمية', unit_label),
        ))
    return rows


def _build_groups(filters, user, scope, events):
    queryset = EventGroup.objects.select_related(
        'event', 'event__program', 'center', 'hall', 'external_entity').filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.number('centerId'):
        queryset = queryset.filter(center_id=filters.number('centerId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('deliveryType'):
        queryset = queryset.filter(delivery_type=filters.text('deliveryType'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    rows = []
    for group in queryset.order_by('start_date')[:DETAIL_LIMIT]:
        place = group.center.name if group.center else (group.external_entity.name if group.external_entity else None)
        rows.append(_row(
            ('الكود', group.code), ('الحدث', group.event.code),
            ('البرنامج', group.event.program.name if group.event.program else None),
            ('المجموعة', group.name), ('البداية', group.start_date), ('النهاية', group.end_date),
            ('السعة', group.capacity), ('نوع التدريب', _display(group, 'delivery_type')),
            ('مكان التنفيذ', place), ('القاعة', group.hall.name if group.hall else None),
            ('الحالة', _display(group, 'status')),
        ))
    return rows


def _build_group_schedule(filters, user, scope, events):
    queryset = EventSession.objects.select_related(
        'trainer', 'day', 'day__group', 'day__group__event', 'day__group__event__program',
        'day__group__hall',
    ).filter(day__group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(day__group__event_id=filters.number('eventId'))
    if filters.number('trainerId'):
        queryset = queryset.filter(trainer_id=filters.number('trainerId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(day__date__gte=start)
    if end:
        queryset = queryset.filter(day__date__lte=end)
    rows = []
    for session in queryset.order_by('day__date', 'start_time')[:DETAIL_LIMIT]:
        group = session.day.group
        event = group.event
        rows.append(_row(
            ('التاريخ', session.day.date), ('الحدث', event.code),
            ('البرنامج', event.program.name if event.program else None),
            ('المجموعة', group.name), ('القاعة', group.hall.name if group.hall else None),
            ('النشاط', _display(session, 'activity_type')), ('العنوان', session.title),
            ('من', session.start_time), ('إلى', session.end_time),
            ('المدرب', session.trainer.full_name if session.trainer else None),
            ('يحتسب تدريبًا', session.counts_as_training),
        ))
    return rows


def _build_hall_bookings(filters, user, scope, events):
    type_labels = {item['value']: item['label'] for item in BOOKING_TYPES}
    start, end = filters.day('from'), filters.day('to')
    has_status = filters.has('status')
    rows = []
    bookings = HallBooking.objects.select_related(
        'hall', 'hall__center', 'event', 'event__program', 'group', 'group__event', 'group__event__program')
    if scope is not None:
        in_scope = hall_schedule_events(user)
        bookings = bookings.filter(Q(event__in=in_scope) | Q(group__event__in=in_scope))
    if filters.number('centerId'):
        bookings = bookings.filter(hall__center_id=filters.number('centerId'))
    if filters.number('hallId'):
        bookings = bookings.filter(hall_id=filters.number('hallId'))
    if filters.number('programId'):
        bookings = bookings.filter(
            Q(event__program_id=filters.number('programId')) | Q(group__event__program_id=filters.number('programId')))
    if has_status:
        bookings = bookings.filter(status=filters.text('status'))
    if start:
        bookings = bookings.filter(end_at__date__gte=start)
    if end:
        bookings = bookings.filter(start_at__date__lte=end)
    linked_group_ids = set()
    for booking in bookings.order_by('-start_at')[:DETAIL_LIMIT]:
        program = event_code = group_name = None
        if booking.event:
            program = booking.event.program.name if booking.event.program else None
            event_code = booking.event.code
        if booking.group:
            linked_group_ids.add(booking.group_id)
            group_name = booking.group.name
            event_code = event_code or booking.group.event.code
            if not program and booking.group.event.program:
                program = booking.group.event.program.name
        rows.append(_row(
            ('المركز', booking.hall.center.name if booking.hall.center else None),
            ('القاعة', booking.hall.name),
            ('نوع الحجز', type_labels.get(booking.booking_type, booking.booking_type)),
            ('من', booking.start_at), ('إلى', booking.end_at),
            ('البرنامج', program), ('الحدث', event_code), ('المجموعة', group_name),
            ('عدد المتدربين', booking.expected_attendees), ('حالة الحجز', _display(booking, 'status')),
            ('ملاحظات', booking.notes or None),
        ))
    if not has_status:
        groups = EventGroup.objects.select_related('hall', 'hall__center', 'event', 'event__program').filter(
            hall__isnull=False, event__in=scoped_events(user)).exclude(
            Q(status=Statuses.CANCELLED) | Q(event__status=Statuses.CANCELLED) | Q(id__in=linked_group_ids))
        if filters.number('centerId'):
            groups = groups.filter(hall__center_id=filters.number('centerId'))
        if filters.number('hallId'):
            groups = groups.filter(hall_id=filters.number('hallId'))
        if filters.number('programId'):
            groups = groups.filter(event__program_id=filters.number('programId'))
        if start:
            groups = groups.filter(end_date__gte=start)
        if end:
            groups = groups.filter(start_date__lte=end)
        for group in groups.order_by('-start_date')[:DETAIL_LIMIT]:
            rows.append(_row(
                ('المركز', group.hall.center.name if group.hall.center else None),
                ('القاعة', group.hall.name), ('نوع الحجز', type_labels['Training']),
                ('من', group.start_date), ('إلى', group.end_date),
                ('البرنامج', group.event.program.name if group.event.program else None),
                ('الحدث', group.event.code), ('المجموعة', group.name),
                ('عدد المتدربين', group.capacity), ('حالة الحجز', 'معتمد'), ('ملاحظات', None),
            ))
        if not start and not end and not filters.number('programId'):
            halls = Hall.objects.select_related('center').filter(status__in=[Statuses.MAINTENANCE, Statuses.STOPPED])
            if filters.number('centerId'):
                halls = halls.filter(center_id=filters.number('centerId'))
            if filters.number('hallId'):
                halls = halls.filter(id=filters.number('hallId'))
            for hall in halls.order_by('center__name', 'name')[:DETAIL_LIMIT]:
                label = 'صيانة' if hall.status == Statuses.MAINTENANCE else 'عدم إتاحة'
                rows.append(_row(
                    ('المركز', hall.center.name if hall.center else None), ('القاعة', hall.name),
                    ('نوع الحجز', label), ('من', None), ('إلى', None),
                    ('البرنامج', None), ('الحدث', None), ('المجموعة', None),
                    ('عدد المتدربين', None), ('حالة الحجز', 'غير متاح'),
                    ('ملاحظات', hall.description or None),
                ))
    rows.sort(key=lambda row: (row['من'] is not None, str(row['من']) if row['من'] is not None else ''), reverse=True)
    return rows[:DETAIL_LIMIT]


def _build_group_trainers(filters, user, scope, events):
    queryset = GroupTrainer.objects.select_related(
        'group', 'group__event', 'group__event__program', 'trainer',
    ).filter(group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(group__event_id=filters.number('eventId'))
    if filters.number('trainerId'):
        queryset = queryset.filter(trainer_id=filters.number('trainerId'))
    rows = []
    for assignment in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', assignment.group.event.code),
            ('البرنامج', assignment.group.event.program.name if assignment.group.event.program else None),
            ('المجموعة', assignment.group.name),
            ('المدرب', assignment.trainer.full_name if assignment.trainer else assignment.trainer_name),
            ('نوع التكليف', _display(assignment, 'assignment_type')),
            ('الساعات المحتسبة', assignment.calculated_hours),
            ('حالة التأكيد', _display(assignment, 'confirmation_status')),
        ))
    return rows


def _build_group_equipment(filters, user, scope, events):
    queryset = GroupEquipment.objects.select_related(
        'group', 'group__event', 'equipment_type',
    ).filter(group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(group__event_id=filters.number('eventId'))
    if filters.number('centerId'):
        queryset = queryset.filter(group__center_id=filters.number('centerId'))
    rows = []
    for item in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', item.group.event.code), ('المجموعة', item.group.name),
            ('التجهيز', item.equipment_type.name), ('المطلوب', item.required_qty),
            ('المتاح', item.available_qty),
            ('العجز', max(0, item.required_qty - item.available_qty)),
            ('مصدر التوريد', _display(item, 'supply_source')),
            ('الحالة', _display(item, 'status')),
        ))
    return rows


def _build_group_materials(filters, user, scope, events):
    queryset = GroupMaterial.objects.select_related(
        'group', 'group__event', 'group__event__program', 'material', 'material_version',
    ).filter(group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(group__event_id=filters.number('eventId'))
    if filters.number('categoryId'):
        queryset = queryset.filter(material__category_id=filters.number('categoryId'))
    rows = []
    for item in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', item.group.event.code),
            ('البرنامج', item.group.event.program.name if item.group.event.program else None),
            ('المجموعة', item.group.name), ('المادة', item.material.name),
            ('الإصدار', item.material_version.version_no if item.material_version else None),
            ('مستوى الوصول', item.access_level),
        ))
    return rows


def _build_group_issues(filters, user, scope, events):
    queryset = GroupIssue.objects.select_related('group', 'group__event').filter(
        group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(group__event_id=filters.number('eventId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    for issue in queryset.order_by('-created_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', issue.group.event.code), ('المجموعة', issue.group.name),
            ('التصنيف', _display(issue, 'category')), ('الوصف', issue.description),
            ('الحالة', _display(issue, 'status')), ('الحل', issue.resolution),
            ('أبلغ بواسطة', issue.reported_by), ('حل بواسطة', issue.resolved_by),
            ('تاريخ الحل', issue.resolved_at),
        ))
    return rows


def _build_nominations(filters, user, scope, events):
    queryset = _scope_filter(
        Nomination.objects.select_related('event', 'group'), 'org_unit_code', scope,
    ).filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    rows = []
    for nomination in queryset.order_by('employee_name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', nomination.event.code),
            ('المجموعة', nomination.group.name if nomination.group else None),
            ('رقم الملف', nomination.employee_file_number), ('الموظف', nomination.employee_name),
            ('الوحدة', nomination.org_unit_name), ('الوظيفة', nomination.job_title),
            ('الحالة', _display(nomination, 'status')), ('قائمة انتظار', nomination.is_waitlist),
            ('تاريخ التأكيد', nomination.confirmed_at),
        ))
    return rows


def _build_nominations_summary(filters, user, scope, events):
    queryset = _scope_filter(
        Nomination.objects.select_related('event'), 'org_unit_code', scope,
    ).filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    grouped = {}
    for nomination in queryset[:DETAIL_LIMIT]:
        grouped.setdefault((nomination.event_id, nomination.org_unit_name or 'غير محدد'), []).append(nomination)
    rows = []
    for (_, unit), items in grouped.items():
        rows.append(_row(
            ('الحدث', items[0].event.code), ('الوحدة', unit),
            ('إجمالي المرشحين', len(items)),
            ('مؤكد', sum(1 for item in items if item.status == 'Confirmed')),
            ('معتذر', sum(1 for item in items if item.status == 'Apology')),
            ('قائمة انتظار', sum(1 for item in items if item.is_waitlist or item.status == 'Waitlist')),
        ))
    rows.sort(key=lambda row: row['إجمالي المرشحين'], reverse=True)
    return rows


def _build_apologies(filters, user, scope, events):
    queryset = NominationApology.objects.select_related('nomination', 'event')
    if scope is not None:
        queryset = queryset.filter(nomination__org_unit_code__in=scope) if scope else queryset.none()
    queryset = queryset.filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('type'):
        queryset = queryset.filter(type=filters.text('type'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    for apology in queryset.order_by('-created_at')[:DETAIL_LIMIT]:
        nomination = apology.nomination
        rows.append(_row(
            ('الحدث', apology.event.code),
            ('رقم الملف', nomination.employee_file_number if nomination else None),
            ('الموظف', nomination.employee_name if nomination else None),
            ('النوع', _display(apology, 'type')),
            ('السبب', REASON_LABELS.get(apology.reason, apology.reason)),
            ('البديل', apology.substitute_name), ('الحالة', _display(apology, 'status')),
            ('تاريخ القرار', apology.decided_at),
        ))
    return rows


def _build_delegations(filters, user, scope, events):
    queryset = NominationDelegation.objects.select_related('event').filter(event__in=scoped_events(user))
    if scope is not None:
        if not scope:
            queryset = queryset.none()
        else:
            queryset = queryset.filter(
                Q(from_org_unit_code__in=scope) | Q(to_org_unit_code__in=scope))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    for delegation in queryset.order_by('-created_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', delegation.event.code), ('من وحدة', delegation.from_org_unit_code),
            ('إلى وحدة', delegation.to_org_unit_name),
            ('المدير المفوض', delegation.to_manager_name),
            ('العدد المفوض', delegation.delegated_count), ('آخر موعد', delegation.deadline),
            ('الحالة', _display(delegation, 'status')),
        ))
    return rows


def _attendance_queryset(filters, user, scope):
    queryset = _scope_filter(
        AttendanceRecord.objects.select_related(
            'sheet', 'sheet__group', 'sheet__group__event', 'sheet__day'), 'org_unit_code', scope,
    ).filter(sheet__group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(sheet__group__event_id=filters.number('eventId'))
    if filters.number('centerId'):
        queryset = queryset.filter(sheet__group__center_id=filters.number('centerId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(sheet__day__date__gte=start)
    if end:
        queryset = queryset.filter(sheet__day__date__lte=end)
    return queryset


def _build_attendance(filters, user, scope, events):
    rows = []
    for record in _attendance_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', record.sheet.group.event.code), ('المجموعة', record.sheet.group.name),
            ('التاريخ', record.sheet.day.date),
            ('رقم الملف', record.employee_file_number), ('الموظف', record.employee_name),
            ('الوحدة', record.org_unit_name), ('الحالة', _display(record, 'status')),
            ('ساعات فعلية', record.actual_hours),
        ))
    return rows


def _build_attendance_summary(filters, user, scope, events):
    grouped = {}
    for record in _attendance_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        key = (record.employee_file_number, record.employee_name, record.org_unit_name)
        grouped.setdefault(key, []).append(record)
    rows = []
    for (file_number, employee_name, unit), items in grouped.items():
        total = len(items)
        present = sum(1 for item in items if item.status in {'Present', 'Partial'})
        absent = sum(1 for item in items if item.status == 'Absent')
        rows.append(_row(
            ('رقم الملف', file_number), ('الموظف', employee_name), ('الوحدة', unit),
            ('أيام مسجلة', total), ('حضور', present), ('غياب', absent),
            ('نسبة الحضور', _ratio(present, total)),
        ))
    rows.sort(key=lambda row: row['أيام مسجلة'], reverse=True)
    return rows


def _build_attendance_by_day(filters, user, scope, events):
    grouped = {}
    for record in _attendance_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        key = (record.sheet.day.date, record.sheet.group_id, record.sheet.group.name,
               record.sheet.group.event.code)
        grouped.setdefault(key, []).append(record)
    rows = []
    for (day, _, group_name, event_code), items in grouped.items():
        total = len(items)
        present = sum(1 for item in items if item.status == 'Present')
        absent = sum(1 for item in items if item.status == 'Absent')
        partial = sum(1 for item in items if item.status == 'Partial')
        rows.append(_row(
            ('التاريخ', day), ('الحدث', event_code), ('المجموعة', group_name),
            ('حاضر', present), ('غائب', absent), ('حضور جزئي', partial),
            ('نسبة الحضور', _ratio(present + partial, total)),
        ))
    rows.sort(key=lambda row: row['التاريخ'])
    return rows


def _build_absences(filters, user, scope, events):
    queryset = _attendance_queryset(filters, user, scope).filter(status='Absent')
    rows = []
    for record in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', record.sheet.group.event.code), ('المجموعة', record.sheet.group.name),
            ('التاريخ', record.sheet.day.date),
            ('رقم الملف', record.employee_file_number), ('الموظف', record.employee_name),
            ('الوحدة', record.org_unit_name),
        ))
    return rows


def _results_queryset(filters, user, scope):
    queryset = _scope_filter(
        TrainingResult.objects.select_related('event', 'group'), 'org_unit_code', scope,
    ).filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    return queryset


def _build_results(filters, user, scope, events):
    queryset = _results_queryset(filters, user, scope)
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    rows = []
    for result in queryset.order_by('employee_name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', result.event.code), ('المجموعة', result.group.name),
            ('رقم الملف', result.employee_file_number), ('الموظف', result.employee_name),
            ('الوحدة', result.org_unit_name), ('نسبة الحضور', result.attendance_percent),
            ('الدرجة النهائية', result.final_score), ('النتيجة', _display(result, 'status')),
            ('معتمد', result.approved),
        ))
    return rows


def _build_test_scores(filters, user, scope, events):
    queryset = AssessmentScore.objects.select_related(
        'test', 'test__group', 'test__group__event').filter(test__group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(test__group__event_id=filters.number('eventId'))
    if filters.has('testType'):
        queryset = queryset.filter(test__test_type=filters.text('testType'))
    rows = []
    for score in queryset[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', score.test.group.event.code), ('المجموعة', score.test.group.name),
            ('الاختبار', score.test.name), ('النوع', _display(score.test, 'test_type')),
            ('رقم الملف', score.employee_file_number), ('الموظف', score.employee_name),
            ('الدرجة', score.score), ('الدرجة القصوى', score.test.max_score),
            ('المحاولة', score.attempt_no),
        ))
    return rows


def _build_certificates(filters, user, scope, events):
    queryset = Certificate.objects.select_related('event')
    if scope is not None:
        queryset = queryset.filter(result__org_unit_code__in=scope) if scope else queryset.none()
    queryset = queryset.filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('type'):
        queryset = queryset.filter(type=filters.text('type'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(issued_at__date__gte=start)
    if end:
        queryset = queryset.filter(issued_at__date__lte=end)
    rows = []
    for certificate in queryset.order_by('-issued_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', certificate.code), ('رقم الملف', certificate.employee_file_number),
            ('الموظف', certificate.employee_name), ('البرنامج', certificate.program_name),
            ('الحدث', certificate.event_code), ('المجموعة', certificate.group_name),
            ('النوع', _display(certificate, 'type')),
            ('من', certificate.from_date), ('إلى', certificate.to_date),
            ('الساعات', certificate.hours), ('تاريخ الإصدار', certificate.issued_at),
            ('ملغاة', certificate.revoked),
        ))
    return rows


def _build_results_summary(filters, user, scope, events):
    grouped = {}
    for result in _results_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        grouped.setdefault(result.event_id, []).append(result)
    rows = []
    for items in grouped.values():
        rows.append(_row(
            ('الحدث', items[0].event.code), ('عدد النتائج', len(items)),
            ('ناجح', sum(1 for item in items if item.status == 'Passed')),
            ('راسب', sum(1 for item in items if item.status == 'Failed')),
            ('غير مكتمل', sum(1 for item in items if item.status == 'Incomplete')),
            ('متوسط الدرجة', _average(item.final_score for item in items)),
            ('متوسط الحضور', _average(item.attendance_percent for item in items)),
        ))
    rows.sort(key=lambda row: row['عدد النتائج'], reverse=True)
    return rows


def _build_attendance_results(filters, user, scope, events):
    org_code = filters.text('orgUnitCode') if filters.has('orgUnitCode') else None
    result_status = filters.text('status') if filters.has('status') else None
    if filters.number('groupId'):
        queryset = TrainingResult.objects.select_related('event', 'group', 'nomination').filter(
            group_id=filters.number('groupId'), event__in=scoped_events(user))
        if org_code:
            queryset = queryset.filter(org_unit_code=org_code)
        if result_status:
            queryset = queryset.filter(status=result_status)
        attendance_status = filters.text('attendanceStatus') if filters.has('attendanceStatus') else None
        if attendance_status == 'Present':
            queryset = queryset.filter(attendance_percent__gt=0)
        elif attendance_status == 'Absent':
            queryset = queryset.filter(attendance_percent__lte=0)
        elif attendance_status == 'Partial':
            queryset = queryset.filter(attendance_percent__gt=0, attendance_percent__lt=100)
        result_list = list(queryset.order_by('employee_name')[:DETAIL_LIMIT])
        employees = {
            emp.file_number: emp.job_title
            for emp in Employee.objects.filter(file_number__in=[r.employee_file_number for r in result_list])
        }
        rows = []
        for result in result_list:
            job = (result.nomination.job_title if result.nomination else None) or employees.get(result.employee_file_number)
            rows.append(_row(
                ('الحدث', result.event.code), ('المجموعة', result.group.name),
                ('رقم الملف', result.employee_file_number), ('الموظف', result.employee_name),
                ('الوحدة', result.org_unit_name), ('الوظيفة', job),
                ('حالة الحضور', 'حاضر' if (result.attendance_percent or 0) > 0 else 'متخلف'),
                ('نسبة الحضور', result.attendance_percent), ('الدرجة النهائية', result.final_score),
                ('النتيجة', _display(result, 'status')), ('معتمد', result.approved),
            ))
        return rows
    groups = EventGroup.objects.select_related('event', 'event__program').filter(event__in=scoped_events(user))
    if filters.number('programId'):
        groups = groups.filter(event__program_id=filters.number('programId'))
    if filters.number('eventId'):
        groups = groups.filter(event_id=filters.number('eventId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        groups = groups.filter(start_date__gte=start)
    if end:
        groups = groups.filter(end_date__lte=end)
    group_list = list(groups.order_by('-start_date', 'name')[:DETAIL_LIMIT])
    group_ids = [group.id for group in group_list]
    res_queryset = TrainingResult.objects.filter(group_id__in=group_ids)
    if org_code:
        res_queryset = res_queryset.filter(org_unit_code=org_code)
    if result_status:
        res_queryset = res_queryset.filter(status=result_status)
    results_by_group = {}
    for res in res_queryset.values('group_id', 'status', 'attendance_percent'):
        results_by_group.setdefault(res['group_id'], []).append(res)
    confirmed = {
        row['group_id']: row['total']
        for row in Nomination.objects.filter(group_id__in=group_ids, status='Confirmed')
        .values('group_id').annotate(total=Count('id'))
    }
    rows = []
    for group in group_list:
        res = results_by_group.get(group.id, [])
        attended = sum(1 for item in res if (item['attendance_percent'] or 0) > 0)
        passed = sum(1 for item in res if item['status'] == 'Passed')
        failed = sum(1 for item in res if item['status'] == 'Failed')
        nominees = confirmed.get(group.id, 0)
        rows.append(_row(
            ('البرنامج', group.event.program.name if group.event.program else None),
            ('الحدث', group.event.code), ('المجموعة', group.name),
            ('المرشحون', nominees), ('الحاضرون', attended),
            ('المجتازون', passed), ('غير المجتازين', failed),
            ('المتخلفون عن الحضور', max(0, nominees - attended)),
            ('نسبة الحضور', _average([item['attendance_percent'] for item in res])),
            ('نسبة الاجتياز', _ratio(passed, len(res))),
        ))
    return rows


def _build_employee_training_record(filters, user, scope, events):
    queryset = TrainingResult.objects.select_related(
        'event', 'event__program', 'event__program__category', 'group',
        'group__external_entity', 'group__center', 'nomination',
    ).filter(approved=True, event__in=scoped_events(user))
    if scope is not None:
        queryset = queryset.filter(org_unit_code__in=scope) if scope else queryset.none()
    if filters.has('fileNumber'):
        queryset = queryset.filter(employee_file_number=filters.text('fileNumber'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.number('programId'):
        queryset = queryset.filter(event__program_id=filters.number('programId'))
    if filters.number('categoryId'):
        queryset = queryset.filter(event__program__category_id=filters.number('categoryId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(group__start_date__gte=start)
    if end:
        queryset = queryset.filter(group__end_date__lte=end)
    if filters.number('jobTitleId'):
        job_name = JobTitle.objects.filter(pk=filters.number('jobTitleId')).values_list('name', flat=True).first()
        if job_name:
            employee_files = Employee.objects.filter(job_title=job_name).values('file_number')
            queryset = queryset.filter(Q(nomination__job_title=job_name) | (
                (Q(nomination__isnull=True) | Q(nomination__job_title='')) & Q(employee_file_number__in=employee_files)))
        else:
            queryset = queryset.none()
    if filters.has('source'):
        requests = IndividualTrainingRequest.objects.filter(status=Statuses.APPROVED,
            event_id=OuterRef('event_id'), employee_file_number=OuterRef('employee_file_number'))
        queryset = queryset.annotate(is_individual=Exists(requests)).filter(
            is_individual=filters.text('source') == 'Individual')
    result_list = list(queryset.order_by('employee_file_number', '-group__start_date')[:DETAIL_LIMIT])
    certificates = {
        certificate.result_id: certificate
        for certificate in Certificate.objects.filter(
            result_id__in=[result.id for result in result_list], revoked=False)
    }
    employees = {
        emp.file_number: (emp.job_title, emp.email)
        for emp in Employee.objects.filter(file_number__in=[result.employee_file_number for result in result_list])
    }
    individual = set(IndividualTrainingRequest.objects.filter(
        status=Statuses.APPROVED, event_id__in=[result.event_id for result in result_list],
    ).values_list('employee_file_number', 'event_id'))
    rows = []
    for result in result_list:
        certificate = certificates.get(result.id)
        program = result.event.program
        group = result.group
        job, email = employees.get(result.employee_file_number, (None, None))
        job = (result.nomination.job_title if result.nomination else None) or job
        entity = group.external_entity.name if group and group.external_entity else (
            group.center.name if group and group.center else 'داخلي')
        hours = certificate.hours if certificate and certificate.hours else (program.suggested_hours if program else None)
        source = 'فردي' if (result.employee_file_number, result.event_id) in individual else 'منظم'
        rows.append(_row(
            ('رقم الملف', result.employee_file_number), ('الموظف', result.employee_name),
            ('الوحدة', result.org_unit_name), ('الوظيفة', job), ('البريد الإلكتروني', email),
            ('البرنامج', program.name if program else None),
            ('التصنيف', program.category.name if program and program.category else None),
            ('الجهة المنفذة', entity),
            ('من', group.start_date if group else None), ('إلى', group.end_date if group else None),
            ('الساعات', hours), ('نسبة الحضور', result.attendance_percent),
            ('الدرجة النهائية', result.final_score), ('النتيجة', _display(result, 'status')),
            ('كود الشهادة', certificate.code if certificate else None),
            ('نوع الشهادة', _display(certificate, 'type') if certificate else None),
            ('مصدر التدريب', source),
        ))
    return rows


def _evaluation_queryset(filters, user, *, frozen=False):
    queryset = EvaluationResponse.objects.select_related('template', 'event', 'group').prefetch_related(
        'answers__question').filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('type'):
        if frozen:
            queryset = queryset.filter(Q(template_version__type=filters.text('type')) | (
                (Q(template_version__isnull=True) | Q(template_version__type='')) & Q(template__type=filters.text('type'))))
        else:
            queryset = queryset.filter(template__type=filters.text('type'))
    if filters.number('programId'):
        queryset = queryset.filter(event__program_id=filters.number('programId'))
    if filters.number('templateId'):
        queryset = queryset.filter(template_id=filters.number('templateId'))
    if filters.number('trainerId'):
        file_number = Trainer.objects.filter(id=filters.number('trainerId')).values_list('file_number', flat=True).first()
        queryset = queryset.filter(subject_file_number=file_number) if file_number else queryset.none()
    if filters.number('providerId'):
        name = ExternalEntity.objects.filter(id=filters.number('providerId')).values_list('name', flat=True).first()
        condition = Q(group__external_entity_id=filters.number('providerId'))
        if name:
            condition |= Q(subject_name=name)
        queryset = queryset.filter(condition)
    if filters.number('centerId'):
        queryset = queryset.filter(group__center_id=filters.number('centerId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(responded_at__date__gte=start)
    if end:
        queryset = queryset.filter(responded_at__date__lte=end)
    return queryset


def _response_average(response):
    numbers = [answer.number_value for answer in response.answers.all() if answer.number_value is not None]
    return _average(numbers)


def _build_evaluations(filters, user, scope, events):
    rows = []
    for response in _evaluation_queryset(filters, user).order_by('-responded_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('النموذج', response.template.name), ('النوع', _display(response.template, 'type')),
            ('الحدث', response.event.code if response.event else None),
            ('المقيّم', 'مجهول' if response.anonymous else response.responded_by),
            ('الموضوع', response.subject_name or response.subject_file_number
             or ('مجهول' if response.anonymous else '—')),
            ('تاريخ الاستجابة', response.responded_at), ('متوسط الدرجة', _response_average(response)),
        ))
    return rows


def _attended_counts(event_ids):
    """عدد الحاضرين فعليًا لكل حدث — مقام نسبة الاستجابة بدل الترشيحات المؤكدة."""
    if not event_ids:
        return {}
    return {
        row['sheet__group__event_id']: row['total']
        for row in AttendanceRecord.objects.filter(
            sheet__group__event_id__in=event_ids, status__in=('Present', 'Partial'),
        ).values('sheet__group__event_id').annotate(
            total=Count('employee_file_number', distinct=True))
    }


def _build_evaluation_summary(filters, user, scope, events):
    responses = list(_evaluation_queryset(filters, user)[:DETAIL_LIMIT])
    event_ids = {response.event_id for response in responses if response.event_id}
    attended = _attended_counts(event_ids)
    grouped = {}
    for response in responses:
        key = (response.template_id, response.event_id, response.subject_file_number, response.subject_name)
        grouped.setdefault(key, []).append(response)
    rows = []
    for (_, event_id, subject_file, subject_name), items in grouped.items():
        template = items[0].template
        event = items[0].event
        respondents = len({
            ('paper', response.paper_form_id) if response.source == 'Paper' and response.paper_form_id
            else ('paper', response.pk) if response.source == 'Paper'
            else ('user', response.responded_by, response.audience)
            for response in items
            if response.source == 'Paper' or response.responded_by
        })
        numbers = []
        question_values = {}
        notes = []
        for response in items:
            for answer in response.answers.all():
                if answer.number_value is not None:
                    numbers.append(answer.number_value)
                    question_values.setdefault(answer.question_id, [answer.question.text, []])[1].append(answer.number_value)
                if answer.text_value:
                    notes.append(answer.text_value)
        question_results = '؛ '.join(f'{text}: {_average(values)}' for text, values in question_values.values())
        rows.append(_row(
            ('النموذج', template.name), ('النوع', _display(template, 'type')),
            ('الحدث', event.code if event else None),
            ('الموضوع', subject_name or subject_file
             or ('مجهول' if items[0].anonymous else None)),
            ('عدد المستجيبين', respondents),
            ('نسبة الاستجابة', _ratio(respondents, attended.get(event_id, 0))),
            ('متوسط التقييم', _average(numbers)),
            ('نتائج الأسئلة', question_results or None),
            ('الملاحظات', '؛ '.join(notes)[:400] or None),
        ))
    rows.sort(key=lambda row: row['عدد المستجيبين'], reverse=True)
    return rows


def _build_trainers(filters, user, scope, events):
    queryset = _scope_filter(Trainer.objects.all(), 'org_unit_code', scope)
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    for trainer in queryset.order_by('full_name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('رقم الملف', trainer.file_number), ('الاسم', trainer.full_name),
            ('الوظيفة', trainer.job_title), ('الوحدة', trainer.org_unit_name),
            ('سنوات الخبرة', trainer.years_experience), ('المؤهل', trainer.qualifications),
            ('تاريخ الاعتماد', trainer.accreditation_date),
            ('انتهاء الاعتماد', trainer.accreditation_expiry), ('الحالة', _display(trainer, 'status')),
        ))
    return rows


def _build_trainer_load(filters, user, scope, events):
    queryset = GroupTrainer.objects.select_related(
        'group', 'group__event', 'trainer').filter(group__event__in=scoped_events(user))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(group__start_date__gte=start)
    if end:
        queryset = queryset.filter(group__end_date__lte=end)
    grouped = {}
    for assignment in queryset[:DETAIL_LIMIT]:
        name = assignment.trainer.full_name if assignment.trainer else (assignment.trainer_name or 'غير محدد')
        grouped.setdefault(name, []).append(assignment)
    rows = []
    for name, items in grouped.items():
        rows.append(_row(
            ('المدرب', name), ('عدد التكليفات', len(items)),
            ('الساعات المحتسبة', sum(item.calculated_hours for item in items)),
            ('عدد الأنشطة', len({item.group_id for item in items})),
        ))
    rows.sort(key=lambda row: row['الساعات المحتسبة'], reverse=True)
    return rows


def _build_halls(filters, user, scope, events):
    queryset = Hall.objects.select_related('center')
    if filters.number('centerId'):
        queryset = queryset.filter(center_id=filters.number('centerId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('hallType'):
        queryset = queryset.filter(hall_type=filters.text('hallType'))
    rows = []
    for hall in queryset.order_by('name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', hall.code), ('القاعة', hall.name),
            ('المركز', hall.center.name if hall.center else None),
            ('النوع', _display(hall, 'hall_type')), ('السعة', hall.capacity),
            ('مهيأة لذوي الإعاقة', hall.accessible_for_disabled), ('الحالة', _display(hall, 'status')),
        ))
    return rows


def _build_equipment(filters, user, scope, events):
    queryset = CenterEquipment.objects.select_related('equipment_type', 'center', 'center__governorate', 'hall')
    if filters.number('centerId'):
        queryset = queryset.filter(center_id=filters.number('centerId'))
    if filters.number('governorateId'):
        queryset = queryset.filter(center__governorate_id=filters.number('governorateId'))
    if filters.number('hallId'):
        queryset = queryset.filter(hall_id=filters.number('hallId'))
    if filters.number('equipmentTypeId'):
        queryset = queryset.filter(equipment_type_id=filters.number('equipmentTypeId'))
    if filters.has('placement'):
        queryset = queryset.filter(placement_type=filters.text('placement'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    items = list(queryset.order_by('center__name', 'hall__name', 'equipment_type__name')[:DETAIL_LIMIT])
    rows = []
    grand_total = grand_usable = 0
    for _, center_items in groupby(items, key=lambda item: item.center_id):
        center_items = list(center_items)
        center_obj = center_items[0].center
        center_name = center_obj.name if center_obj else None
        gov = center_obj.governorate.name if center_obj and center_obj.governorate else None
        center_total = center_usable = 0
        for _, hall_items in groupby(center_items, key=lambda item: item.hall_id):
            hall_items = list(hall_items)
            hall_obj = hall_items[0].hall
            hall_name = hall_obj.name if hall_obj else 'مشترك بالمركز'
            hall_total = hall_usable = 0
            for item in hall_items:
                hall_total += item.total_qty
                hall_usable += item.usable_qty
                rows.append(_row(
                    ('المركز', center_name), ('المحافظة', gov), ('القاعة', hall_name),
                    ('التجهيز', item.equipment_type.name), ('الوحدة', _display(item.equipment_type, 'unit')),
                    ('الموقع', _display(item, 'placement_type')),
                    ('الكمية الإجمالية', item.total_qty), ('الكمية الصالحة', item.usable_qty),
                    ('نوع الإتاحة', _display(item, 'mobility_type')), ('الحالة', _display(item, 'status')),
                ))
            rows.append(_row(
                ('المركز', center_name), ('المحافظة', gov), ('القاعة', hall_name),
                ('التجهيز', 'إجمالي القاعة'), ('الوحدة', None), ('الموقع', None),
                ('الكمية الإجمالية', hall_total), ('الكمية الصالحة', hall_usable),
                ('نوع الإتاحة', None), ('الحالة', None),
            ))
            center_total += hall_total
            center_usable += hall_usable
        rows.append(_row(
            ('المركز', center_name), ('المحافظة', gov), ('القاعة', None),
            ('التجهيز', 'إجمالي المركز'), ('الوحدة', None), ('الموقع', None),
            ('الكمية الإجمالية', center_total), ('الكمية الصالحة', center_usable),
            ('نوع الإتاحة', None), ('الحالة', None),
        ))
        grand_total += center_total
        grand_usable += center_usable
    if rows:
        rows.append(_row(
            ('المركز', None), ('المحافظة', None), ('القاعة', None), ('التجهيز', 'الإجمالي العام'),
            ('الوحدة', None), ('الموقع', None),
            ('الكمية الإجمالية', grand_total), ('الكمية الصالحة', grand_usable),
            ('نوع الإتاحة', None), ('الحالة', None),
        ))
    return rows


def _build_providers(filters, user, scope, events):
    queryset = ExternalEntity.objects.all()
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('entityType'):
        queryset = queryset.filter(entity_type=filters.text('entityType'))
    rows = []
    for entity in queryset.order_by('name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الكود', entity.code), ('الجهة', entity.name),
            ('النوع', _display(entity, 'entity_type')),
            ('مسؤول التواصل', entity.contact_person), ('الهاتف', entity.phone),
            ('البريد', entity.email), ('الحالة', _display(entity, 'status')),
        ))
    return rows


def _cost_queryset(filters, user, scope):
    queryset = EventCost.objects.select_related('event', 'group').filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.number('programId'):
        queryset = queryset.filter(event__program_id=filters.number('programId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(event__start_date__gte=start)
    if end:
        queryset = queryset.filter(event__end_date__lte=end)
    return queryset


def _build_costs(filters, user, scope, events):
    rows = []
    for cost in _cost_queryset(filters, user, scope).order_by('-id')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', cost.event.code), ('المجموعة', cost.group.name if cost.group else None),
            ('البند', _display(cost, 'cost_item')), ('جهة التحمل', cost.charge_entity),
            ('الكمية', cost.quantity), ('تكلفة الوحدة', cost.unit_cost),
            ('تقديري', cost.estimated_total), ('فعلي', cost.actual_cost), ('العملة', cost.currency),
        ))
    return rows


def _build_costs_summary(filters, user, scope, events):
    grouped = {}
    for cost in _cost_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        grouped.setdefault(cost.event_id, []).append(cost)
    rows = []
    for items in grouped.values():
        estimated = sum((item.estimated_total or Decimal('0')) for item in items)
        actual = sum((item.actual_cost or Decimal('0')) for item in items)
        rows.append(_row(
            ('الحدث', items[0].event.code),
            ('البرنامج', items[0].event.program.name if items[0].event.program else None),
            ('التكلفة التقديرية', estimated), ('التكلفة الفعلية', actual),
            ('الفرق', estimated - actual), ('نسبة التنفيذ', _ratio(actual, estimated)),
        ))
    rows.sort(key=lambda row: row['التكلفة الفعلية'], reverse=True)
    return rows


def _build_costs_by_entity(filters, user, scope, events):
    grouped = {}
    for cost in _cost_queryset(filters, user, scope)[:DETAIL_LIMIT]:
        grouped.setdefault(cost.charge_entity or 'غير محدد', []).append(cost)
    rows = []
    for entity, items in grouped.items():
        rows.append(_row(
            ('جهة التحمل', entity), ('عدد البنود', len(items)),
            ('التكلفة التقديرية', sum((item.estimated_total or Decimal('0')) for item in items)),
            ('التكلفة الفعلية', sum((item.actual_cost or Decimal('0')) for item in items)),
        ))
    rows.sort(key=lambda row: row['التكلفة الفعلية'], reverse=True)
    return rows


def _build_reward_statements(filters, user, scope, events):
    lines = RewardStatementLine.objects.all()
    queryset = RewardStatement.objects.all()
    if scope is not None:
        if not scope:
            return []
        file_numbers = Employee.objects.filter(org_unit_code__in=scope).values('file_number')
        lines = lines.filter(file_number__in=file_numbers)
        queryset = queryset.filter(lines__file_number__in=file_numbers).distinct()
    queryset = queryset.prefetch_related(Prefetch('lines', queryset=lines))
    if filters.has('category'):
        queryset = queryset.filter(category=filters.text('category'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.number('year'):
        queryset = queryset.filter(year=filters.number('year'))
    if filters.number('month'):
        queryset = queryset.filter(month=filters.number('month'))
    rows = []
    month_labels = {option['value']: option['label'] for option in MONTHS}
    for statement in queryset.order_by('-year', '-month', 'category')[:DETAIL_LIMIT]:
        for line in statement.lines.all():
            rows.append(_row(
                ('الفئة', _display(statement, 'category')), ('السنة', statement.year),
                ('الشهر', month_labels.get(str(statement.month), statement.month)),
                ('الرقم الوظيفي', line.file_number),
                ('الاسم', line.full_name), ('الساعات', line.hours),
                ('الساعات المحتسبة', line.capped_hours), ('أجر الساعة', line.hourly_rate),
                ('القيمة', line.amount), ('حالة البيان', _display(statement, 'status')),
            ))
    return rows


def _build_sap_transfers(filters, user, scope, events):
    queryset = SapTransferLog.objects.all()
    if scope is not None:
        if not scope:
            return []
        file_numbers = Employee.objects.filter(org_unit_code__in=scope).values('file_number')
        queryset = queryset.filter(employee_file_number__in=file_numbers)
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    if filters.has('source'):
        queryset = queryset.filter(source=filters.text('source'))
    if filters.has('search'):
        search = filters.text('search')
        queryset = queryset.filter(
            Q(employee_file_number__icontains=search) | Q(program_name__icontains=search))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    rows = []
    for log in queryset.order_by('-created_at')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('مصدر الترحيل', {'Result': 'نتيجة تدريب', 'Registration': 'تسجيل فردي'}.get(
                log.source, log.source)), ('المرجع', log.source_id),
            ('الرقم الوظيفي', log.employee_file_number), ('البرنامج', log.program_name),
            ('الاتجاه', log.direction), ('الحالة', _display(log, 'status')),
            ('المحاولات', log.attempts), ('الخطأ', log.error),
            ('وقت المعالجة', log.processed_at), ('تاريخ الإنشاء', log.created_at),
        ))
    return rows


# ==================== NEW REPORTS FROM EXCEL TEMPLATES ====================

def _build_program_attendees(filters, user, scope, events):
    """كشف أسماء البرنامج - قائمة المتدربين مع التفاصيل الوظيفية والبريد."""
    queryset = _scope_filter(
        Nomination.objects.select_related('event__program', 'group', 'group__event'), 'org_unit_code', scope,
    ).filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.number('groupId'):
        queryset = queryset.filter(group_id=filters.number('groupId'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    rows = []
    nominations = list(queryset.order_by('employee_name', 'pk')[:DETAIL_LIMIT])
    employees = Employee.objects.in_bulk(
        [nom.employee_file_number for nom in nominations], field_name='file_number')
    for nom in nominations:
        emp = employees.get(nom.employee_file_number)
        rows.append(_row(
            ('الحدث', nom.event.code), ('المجموعة', nom.group.name if nom.group else None),
            ('الرقم الوظيفي', nom.employee_file_number), ('اسم المتدرب', nom.employee_name),
            ('الوظيفة', nom.job_title), ('الجهة', nom.org_unit_name),
            ('البريد الإلكتروني', emp.email if emp else None),
            ('حالة الترشيح', _display(nom, 'status')),
        ))
    return rows


def _build_candidates_list(filters, user, scope, events):
    """قاعدة بيانات المرشحين - بيانات تفصيلية للمرشحين."""
    queryset = _scope_filter(
        Nomination.objects.select_related('event__program', 'group', 'group__event', 'group__event__program'), 'org_unit_code', scope,
    ).filter(event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(event_id=filters.number('eventId'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    if filters.has('status'):
        queryset = queryset.filter(status=filters.text('status'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(created_at__date__gte=start)
    if end:
        queryset = queryset.filter(created_at__date__lte=end)
    rows = []
    nominations = list(queryset.order_by('employee_name', 'pk')[:DETAIL_LIMIT])
    employees = Employee.objects.in_bulk(
        [nom.employee_file_number for nom in nominations], field_name='file_number')
    for nom in nominations:
        emp = employees.get(nom.employee_file_number)
        rows.append(_row(
            ('الحدث', nom.event.code), ('البرنامج', nom.event.program.name if nom.event.program else None),
            ('المجموعة', nom.group.name if nom.group else None),
            ('الرقم الوظيفي', nom.employee_file_number), ('اسم المتدرب', nom.employee_name),
            ('الوظيفة', nom.job_title), ('الجهة', nom.org_unit_name),
            ('المؤهل', emp.qualification if emp else None),
            ('تاريخ التعيين', emp.hire_date if emp else None),
            ('البريد الإلكتروني', emp.email if emp else None),
            ('حالة الترشيح', _display(nom, 'status')), ('قائمة انتظار', nom.is_waitlist),
        ))
    return rows


def _build_attendance_in_out(filters, user, scope, events):
    """سجل الحضور والانصراف - تفصيلي يومي مع أوقات الحضور والانصراف."""
    queryset = _scope_filter(
        AttendanceRecord.objects.select_related(
            'sheet', 'sheet__group', 'sheet__group__event', 'sheet__day'), 'org_unit_code', scope,
    ).filter(sheet__group__event__in=scoped_events(user))
    if filters.number('eventId'):
        queryset = queryset.filter(sheet__group__event_id=filters.number('eventId'))
    if filters.number('groupId'):
        queryset = queryset.filter(sheet__group_id=filters.number('groupId'))
    if filters.has('orgUnitCode'):
        queryset = queryset.filter(org_unit_code=filters.text('orgUnitCode'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(sheet__day__date__gte=start)
    if end:
        queryset = queryset.filter(sheet__day__date__lte=end)
    rows = []
    for record in queryset.order_by('sheet__day__date', 'employee_name')[:DETAIL_LIMIT]:
        rows.append(_row(
            ('الحدث', record.sheet.group.event.code), ('المجموعة', record.sheet.group.name),
            ('التاريخ', record.sheet.day.date),
            ('الرقم الوظيفي', record.employee_file_number), ('اسم المتدرب', record.employee_name),
            ('الجهة', record.org_unit_name),
            ('وقت الحضور', record.check_in), ('وقت الانصراف', record.check_out),
            ('الساعات الفعلية', record.actual_hours),
            ('الحالة', _display(record, 'status')),
        ))
    return rows


def _build_evaluations_detailed(filters, user, scope, events):
    from .views.evaluations import version_questions

    queryset = _evaluation_queryset(filters, user, frozen=True).select_related('template_version', 'paper_form')
    rows = []
    frozen_versions = {}
    type_labels = {option['value']: option['label'] for option in EVALUATION_TYPES}
    for response in queryset.order_by('-responded_at', '-pk')[:DETAIL_LIMIT]:
        frozen = {}
        if response.template_version_id:
            if response.template_version_id not in frozen_versions:
                frozen_versions[response.template_version_id] = {
                    q.pk: q for q in version_questions(response.template, response.template_version)}
            frozen = frozen_versions[response.template_version_id]
        for answer in response.answers.all():
            question = frozen.get(answer.question_id, answer.question)
            value = answer.number_value if answer.number_value is not None else (
                answer.text_value or answer.option_value or None)
            version = response.template_version
            rows.append(_row(
                ('النموذج', (version.name if version else '') or response.template.name),
                ('النوع', type_labels.get((version.type if version else '') or response.template.type)),
                ('الحدث', response.event.code if response.event else None),
                ('المجموعة', response.group.name if response.group else None),
                ('رقم الاستمارة', response.paper_form.code if response.paper_form else response.paper_form_no),
                ('السؤال', question.text), ('نوع الإجابة', _display(question, 'answer_type')),
                ('الإجابة', value), ('تاريخ الاستجابة', response.responded_at),
            ))
    return rows

def _build_lecturer_disbursement(filters, user, scope, events):
    return _build_disbursement(filters, user, scope, 'Trainer')

def _build_supervision_disbursement(filters, user, scope, events):
    return _build_disbursement(filters, user, scope, 'Coordinator')


def _build_disbursement(filters, user, scope, category):
    # Amounts are immutable monthly statement results, never per-event estimates.
    queryset = RewardStatementLine.objects.select_related('statement').filter(statement__category=category)
    if scope is not None:
        queryset = queryset.filter(file_number__in=Employee.objects.filter(
            org_unit_code__in=scope).values('file_number'))
    if filters.has('status'):
        queryset = queryset.filter(statement__status=filters.text('status'))
    for field, lookup, year_lookup in [('from', 'gte', 'gt'), ('to', 'lte', 'lt')]:
        value = filters.day(field)
        if value:
            comparison = Q(**{f'statement__year__{year_lookup}': value.year})
            queryset = queryset.filter(comparison | Q(statement__year=value.year,
                **{f'statement__month__{lookup}': value.month}))
    selected_codes = None
    if filters.number('eventId') or filters.number('programId'):
        selected = scoped_events(user)
        if filters.number('eventId'):
            selected = selected.filter(pk=filters.number('eventId'))
        if filters.number('programId'):
            selected = selected.filter(program_id=filters.number('programId'))
        selected_codes = set(selected.values_list('code', flat=True))
    rows = []
    for line in queryset.order_by('-statement__year', '-statement__month', 'full_name', 'pk').iterator():
        if selected_codes is not None and not any(
                item.get('event') in selected_codes for item in (line.calculation or {}).get('sources', [])):
            continue
        statement = line.statement
        rows.append(_row(
            ('البيان', statement.code), ('الشهر', f'{statement.year}-{statement.month:02d}'),
            ('رقم الملف', line.file_number), ('الاسم', line.full_name),
            ('آلية الحساب', 'شرائح الأيام' if statement.policy_snapshot.get('method') == 'DayTiers' else 'بالساعات'),
            ('الساعات', line.hours), ('الأيام المحتسبة', line.counted_days),
            ('الاستحقاق الشهري', line.amount), ('حالة البيان', _display(statement, 'status')),
        ))
        if len(rows) >= DETAIL_LIMIT:
            break
    return rows

def _build_training_inquiry(filters, user, scope, events):
    return _build_employee_training_record(filters, user, scope, events)

def _build_monthly_supervision(filters, user, scope, events):
    year, month = filters.number('year'), filters.number('month')
    if not year or not month:
        return []
    if not 1 <= year <= 9999 or not 1 <= month <= 12:
        raise ValueError('أدخل سنة وشهرًا صحيحين.')
    start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    groups = EventGroup.objects.filter(event__in=events(), start_date__lte=end,
        end_date__gte=start).exclude(status=Statuses.CANCELLED).select_related('event__program')
    if filters.number('programId'):
        groups = groups.filter(event__program_id=filters.number('programId'))
    if filters.number('eventId'):
        groups = groups.filter(event_id=filters.number('eventId'))
    if filters.has('orgUnitCode'):
        if scope is not None and filters.text('orgUnitCode') not in scope:
            return []
        groups = groups.filter(target_units__org_unit_code=filters.text('orgUnitCode')).distinct()
    groups = list(groups.order_by('event__code', 'pk')[:DETAIL_LIMIT])
    assignments = GroupCoordinator.objects.filter(group_id__in=[g.pk for g in groups]).select_related('coordinator')
    if scope is not None:
        files = Employee.objects.filter(org_unit_code__in=scope).values('file_number')
        assignments = assignments.filter(Q(coordinator__file_number__in=files) | Q(coordinator_file_number__in=files))
    coordinators = {}
    for assignment in assignments:
        coordinators.setdefault(assignment.group_id, []).append(assignment)
    sessions = EventSession.objects.filter(day__group_id__in=[g.pk for g in groups],
        day__date__range=(start, end), execution_status='Executed', counts_as_training=True,
        ).select_related('day', 'trainer')
    by_group = {}
    for session in sessions:
        by_group.setdefault(session.day.group_id, []).append(session)
    rows = []
    for group in groups:
        for assignment in coordinators.get(group.pk, []):
            matched = [s for s in by_group.get(group.pk, [])
                       if (assignment.from_date or group.start_date) <= s.day.date <= (assignment.to_date or group.end_date)]
            if not matched:
                continue
            rows.append(_row(
                ('الحدث', group.event.code), ('البرنامج', group.event.program.name), ('المجموعة', group.name),
                ('الشهر', f'{year}-{month:02d}'),
                ('المدربون', '، '.join(sorted({s.trainer.full_name for s in matched if s.trainer_id}))),
                ('رقم الملف', assignment.coordinator.file_number if assignment.coordinator else assignment.coordinator_file_number),
                ('المنسق', assignment.coordinator.full_name if assignment.coordinator else assignment.name),
                ('أيام التنفيذ المعتمد', len({s.day_id for s in matched})),
                ('ساعات التنفيذ المعتمد', (Decimal(EventSession.execution_seconds(matched)) / 3600).quantize(Decimal('0.01'))),
            ))
    return rows

def _build_info_center_statement(filters, user, scope, events):
    """بيان مركز المعلومات - ملخص شامل للأحداث والبرامج والمجموعات والمتدربين والمصروفات."""
    queryset = _event_queryset(filters, user)
    if filters.number('year'):
        queryset = queryset.filter(start_date__year=filters.number('year'))
    if filters.number('programId'):
        queryset = queryset.filter(program_id=filters.number('programId'))
    if filters.number('eventId'):
        queryset = queryset.filter(id=filters.number('eventId'))
    start, end = filters.day('from'), filters.day('to')
    if start:
        queryset = queryset.filter(start_date__gte=start)
    if end:
        queryset = queryset.filter(end_date__lte=end)
    events_list = list(queryset[:DETAIL_LIMIT])
    event_ids = [e.id for e in events_list]
    group_data = {row['event_id']: row for row in EventGroup.objects.filter(
        event_id__in=event_ids).exclude(status=Statuses.CANCELLED).values('event_id').annotate(
            count=Count('pk'), capacity=Sum('capacity'))}
    nom_data = {row['event_id']: row['count'] for row in _scope_filter(
        Nomination.objects.filter(event_id__in=event_ids, status='Confirmed'),
        'org_unit_code', scope).values('event_id').annotate(count=Count('pk'))}
    cost_data = {row['event_id']: row for row in EventCost.objects.filter(
        event_id__in=event_ids).values('event_id').annotate(
            est=Sum('estimated_total'), act=Sum('actual_cost'))}
    rows = []
    for event in events_list:
        groups = group_data.get(event.id, {})
        costs = cost_data.get(event.id, {})
        rows.append(_row(
            ('الحدث', event.code), ('البرنامج', event.program.name if event.program else None),
            ('نوع التدريب', _display(event, 'delivery_type')),
            ('الفترة', f'{event.start_date} — {event.end_date}'),
            ('المستهدف', event.target_count), ('عدد المجموعات', groups.get('count', 0)),
            ('إجمالي السعات', groups.get('capacity', 0)),
            ('المرشحون المؤكدون', nom_data.get(event.id, 0)),
            ('إجمالي التكلفة التقديرية', costs.get('est') or Decimal('0')),
            ('إجمالي التكلفة الفعلية', costs.get('act') or Decimal('0')),
            ('الحالة', _display(event, 'status')),
        ))
    return rows




_BUILDERS = {
    'needs': _build_needs,
    'needs-summary': _build_needs_summary,
    'needs-planning': _build_needs_planning,
    'plans': _build_plans,
    'plan-items': _build_plan_items,
    'plan-execution': _build_plan_execution,
    'programs': _build_programs,
    'events': _build_events,
    'events-summary': _build_events_summary,
    'event-targets': _build_event_targets,
    'assignment-orders': _build_assignment_orders,
    'events-nominations': _build_events_nominations,
    'groups': _build_groups,
    'group-schedule': _build_group_schedule,
    'hall-bookings': _build_hall_bookings,
    'group-trainers': _build_group_trainers,
    'group-equipment': _build_group_equipment,
    'group-materials': _build_group_materials,
    'group-issues': _build_group_issues,
    'nominations': _build_nominations,
    'nominations-summary': _build_nominations_summary,
    'apologies': _build_apologies,
    'delegations': _build_delegations,
    'attendance': _build_attendance,
    'attendance-summary': _build_attendance_summary,
    'attendance-by-day': _build_attendance_by_day,
    'absences': _build_absences,
    'results': _build_results,
    'test-scores': _build_test_scores,
    'certificates': _build_certificates,
    'results-summary': _build_results_summary,
    'attendance-results': _build_attendance_results,
    'employee-training-record': _build_employee_training_record,
    'evaluations': _build_evaluations,
    'evaluation-summary': _build_evaluation_summary,
    'trainers': _build_trainers,
    'trainer-load': _build_trainer_load,
    'halls': _build_halls,
    'equipment': _build_equipment,
    'providers': _build_providers,
    'costs': _build_costs,
    'costs-summary': _build_costs_summary,
    'costs-by-entity': _build_costs_by_entity,
    'reward-statements': _build_reward_statements,
    'sap-transfers': _build_sap_transfers,
    # New reports from Excel templates
    'program-attendees': _build_program_attendees,
    'candidates-list': _build_candidates_list,
    'attendance-in-out': _build_attendance_in_out,
    'evaluations-detailed': _build_evaluations_detailed,
    'lecturer-disbursement': _build_lecturer_disbursement,
    'supervision-disbursement': _build_supervision_disbursement,
    'training-inquiry': _build_training_inquiry,
    'monthly-supervision': _build_monthly_supervision,
    'info-center-statement': _build_info_center_statement,
}
