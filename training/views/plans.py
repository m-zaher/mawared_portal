import json

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max, Prefetch, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.pdf import pdf_response, user_display_name
from core.services import audit, complete_notifications, notify, notify_role
from core.table import Column, TableMixin

from ..forms import build_model_form
from .masters import ModalFormMixin
from ..access import plan_in_scope, scoped_plans, training_need_scope_q
from ..models import (
    PlanItemInitiativeSettings, PRIORITY_CHOICES, Statuses, TrainingPlan, TrainingPlanItem, TrainingPlanVersion,
    TrainingEvent, EventStateHistory, TrainingProgram, TrainingNeed, JobTitle, PlanItemNeed,
)
from accounts.models import OrgUnit


def plan_form_class():
    def extra_clean(form, data):
        start = data.get('start_date')
        end = data.get('end_date')
        if start and end and end < start:
            form.add_error('end_date', 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.')

    return build_model_form(
        TrainingPlan, ['name', 'year', 'start_date', 'end_date', 'estimated_budget', 'objectives_notes'],
        extra_clean=extra_clean,
    )


def plan_item_form_class():
    base_form = build_model_form(TrainingPlanItem, [
        'program', 'title', 'period_from', 'period_to', 'estimated_cost',
        'source_type', 'initiative_reason', 'notes', 'units', 'jobs',
    ])

    class PlanItemForm(base_form):
        delivery_type = forms.ChoiceField(
            choices=[('Internal', 'داخلي'), ('External', 'خارجي')], required=False,
            widget=forms.Select(attrs={'class': 'select'}))
        target_count = forms.IntegerField(
            required=False, min_value=1, widget=forms.NumberInput(attrs={'class': 'input'}))
        groups_count = forms.IntegerField(
            required=False, min_value=1, widget=forms.NumberInput(attrs={'class': 'input'}))
        priority = forms.ChoiceField(
            choices=PRIORITY_CHOICES, required=False,
            widget=forms.Select(attrs={'class': 'select'}))

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # العنوان يُشتق من الاحتياج عند تركه فارغًا، لكنه إجباري للمبادرة المركزية.
            self.fields['title'].required = False
            if 'estimated_cost' in self.fields:
                self.fields['estimated_cost'].widget.attrs.setdefault('min', '0')
            settings = self.instance._initiative_settings() if self.instance.pk else None
            if settings:
                self.initial.update({
                    'delivery_type': settings.delivery_type,
                    'target_count': settings.target_count,
                    'groups_count': settings.groups_count,
                    'priority': settings.priority,
                })

        def clean(self):
            data = super().clean()
            source_type = data.get('source_type')
            title = (data.get('title') or '').strip()
            data['title'] = title
            cost = data.get('estimated_cost')
            if cost is not None and cost < 0:
                self.add_error('estimated_cost', 'التكلفة التقديرية لا يمكن أن تكون سالبة.')
            if source_type == 'CentralInitiative':
                if not title:
                    self.add_error('title', 'عنوان البند مطلوب للمبادرة المركزية.')
                program = data.get('program')
                delivery = data.get('delivery_type')
                if not program:
                    self.add_error('program', 'برنامج المبادرة المركزية مطلوب.')
                elif program.status != Statuses.APPROVED:
                    self.add_error('program', 'اختر برنامجًا معتمدًا للمبادرة المركزية.')
                elif delivery and program.allowed_delivery_type not in {delivery, 'Both'}:
                    self.add_error('delivery_type', 'نوع التنفيذ غير مسموح به في البرنامج المختار.')
                if not (data.get('initiative_reason') or '').strip():
                    self.add_error('initiative_reason', 'مبرر المبادرة المركزية مطلوب.')
                if not data.get('target_count'):
                    self.add_error('target_count', 'العدد المستهدف مطلوب.')
                if not data.get('groups_count'):
                    self.add_error('groups_count', 'عدد المجموعات مطلوب.')
                if not data.get('delivery_type'):
                    self.add_error('delivery_type', 'نوع التنفيذ مطلوب.')
                if not data.get('priority'):
                    self.add_error('priority', 'الأولوية مطلوبة.')
            start = data.get('period_from')
            end = data.get('period_to')
            if start and end and end < start:
                self.add_error('period_to', 'تاريخ نهاية البند يجب أن يكون بعد تاريخ البداية.')
            return data

    return PlanItemForm


PLAN_ITEMS_EDITABLE = {Statuses.DRAFT, Statuses.RETURNED}
NEED_LINKED_STATUSES = {
    Statuses.NEED_CONVERTED, Statuses.NEED_PLANNED_EXECUTION, Statuses.NEED_EXECUTED,
}
NEED_ALLOCATABLE = {Statuses.APPROVED} | NEED_LINKED_STATUSES

PLAN_STATE_NOTES = {
    Statuses.DRAFT: {
        'tone': 'info', 'icon': 'edit',
        'title': 'الخطة في وضع التكوين',
        'body': 'أضف البنود واربط الاحتياجات المعتمدة، ثم رتّب البنود أو احذفها قبل الإرسال للاعتماد.',
    },
    Statuses.RETURNED: {
        'tone': 'warning', 'icon': 'refresh',
        'title': 'أُعيدت الخطة للتعديل',
        'body': 'راجع سبب الإرجاع ثم عدّل البنود. التعديل والترتيب والحذف متاحة الآن.',
    },
    Statuses.PENDING_APPROVAL: {
        'tone': 'warning', 'icon': 'clock',
        'title': 'الخطة بانتظار الاعتماد',
        'body': 'بنود الخطة مقفلة مؤقتًا حفاظًا على النسخة المرسلة حتى يتم اعتمادها أو إرجاعها.',
    },
    Statuses.APPROVED: {
        'tone': 'success', 'icon': 'check',
        'title': 'الخطة معتمدة',
        'body': 'بنود الخطة مقفلة للحفاظ على النسخة المعتمدة. يمكنك إنشاء الأحداث التدريبية ومتابعة تنفيذها.',
    },
    Statuses.IN_PROGRESS: {
        'tone': 'info', 'icon': 'calendar',
        'title': 'الخطة قيد التنفيذ',
        'body': 'بنود الخطة مقفلة بعد بدء التنفيذ. تابع الأحداث والنتائج، وأنشئ حدثًا من أي بند عند الحاجة.',
    },
    Statuses.CLOSED: {
        'tone': 'info', 'icon': 'ban',
        'title': 'الخطة مغلقة',
        'body': 'الخطة وبنودها متاحة للعرض فقط، ولا يمكن إضافة بنود أو أحداث جديدة.',
    },
}


def plan_state_note(plan):
    return PLAN_STATE_NOTES.get(plan.status, PLAN_STATE_NOTES[Statuses.DRAFT])


def available_needs(user):
    """جميع الاحتياجات القابلة للتخصيص ضمن نطاق المستخدم — بدون حد أقصى."""
    needs = TrainingNeed.objects.filter(status__in=NEED_ALLOCATABLE)
    scope = training_need_scope_q(user)
    if scope is not None:
        needs = needs.filter(scope)
    return (needs.select_related('proposed_program', 'category')
            .prefetch_related('job_titles').order_by('code'))


_PRIORITY_RANK = {'High': 0, 'Medium': 1, 'Low': 2}


def need_pool_for(user, plan):
    """لوحة الاحتياجات المعتمدة مع المتبقي القابل للتوزيع داخل الخطة الحالية.

    يُجري 3 queries فقط بغض النظر عن عدد الاحتياجات:
    1. جلب الاحتياجات مع select_related/prefetch_related.
    2. تجميع إجمالي التخصيصات لكل احتياج عبر جميع الخطط.
    3. تجميع تخصيصات هذه الخطة تحديداً.
    """
    needs = list(available_needs(user))
    if not needs:
        return []

    need_ids = [need.pk for need in needs]

    # إجمالي المخصص لكل احتياج عبر جميع الخطط
    totals = {
        row['need_id']: row['total'] or 0
        for row in PlanItemNeed.objects.filter(need_id__in=need_ids)
        .values('need_id').annotate(total=Sum('allocated_count'))
    }
    # ما خُصِّص في هذه الخطة تحديداً
    plan_totals = {
        row['need_id']: row['total'] or 0
        for row in PlanItemNeed.objects.filter(
            plan_item__plan=plan, need_id__in=need_ids,
        ).values('need_id').annotate(total=Sum('allocated_count'))
    }

    priority_label_map = dict(PRIORITY_CHOICES)
    cards = []
    for need in needs:
        cap = need.allocation_cap or 0
        allocated = totals.get(need.pk, 0)
        plan_allocated = plan_totals.get(need.pk, 0)
        remaining = max(0, cap - allocated)
        priority = need.final_priority or need.priority
        cards.append({
            'need': need,
            'cap': cap,
            'allocated': allocated,
            'plan_allocated': plan_allocated,
            'remaining': remaining,
            'linked': plan_allocated > 0,
            'percent': round(min(100, allocated / cap * 100), 1) if cap else 0,
            'priority': priority,
            'priority_label': priority_label_map.get(priority, priority),
            'category_id': need.category_id,
            'missing_data': not need.category_id or not need.proposed_program_id,
            'ready': remaining > 0 and bool(need.category_id and need.proposed_program_id),
            'job_ids': ','.join(str(job.pk) for job in need.job_titles.all()),
            'search_text': f'{need.code} {need.title} {need.org_unit_name}'.lower(),
        })
    cards.sort(key=lambda card: (
        card['remaining'] <= 0,
        _PRIORITY_RANK.get(card['priority'], 3),
        card['need'].code,
    ))
    return cards


def pool_stats_for(cards):
    total_cap = sum(card['cap'] for card in cards)
    allocated = sum(min(card['allocated'], card['cap']) for card in cards)
    return {
        'total': len(cards),
        'remaining': sum(1 for card in cards if card['remaining'] > 0),
        'ready': sum(1 for card in cards if card.get('ready')),
        'completed': sum(1 for card in cards if card['remaining'] <= 0),
        'remaining_units': sum(card['remaining'] for card in cards),
        'total_cap': total_cap,
        'allocated': allocated,
        'coverage': round(allocated / total_cap * 100, 1) if total_cap else 0,
    }


def item_checks_for(item):
    """قائمة تحقق بسيطة تُظهر جاهزية بند الخطة بصريًا."""
    units = list(item.units.all())
    jobs = list(item.jobs.all())
    needs = list(item.need_links.all())
    checks = [
        ('البرنامج', bool(item.program_id)),
        ('الفترة', bool(item.period_from and item.period_to)),
        ('الوظائف', bool(jobs)),
        ('الاحتياجات', item.source_type == 'CentralInitiative' or bool(needs)),
        ('الموارد', bool(units) or bool(item.estimated_cost) or bool((item.notes or '').strip())),
    ]
    met = sum(1 for _, ok in checks if ok)
    return ([{'label': label, 'ok': ok} for label, ok in checks],
            round(met / len(checks) * 100))


def plan_submission_error(plan):
    items = list(plan.items.select_related('program', 'initiative_settings')
                 .prefetch_related('need_links__need'))
    if not items:
        return 'أضف بندًا واحدًا على الأقل قبل إرسال الخطة للاعتماد.'
    for item in items:
        links = list(item.need_links.all())
        error = ''
        if not item.program_id or item.program.status != Statuses.APPROVED:
            error = 'اختر برنامجًا معتمدًا.'
        elif item.program.allowed_delivery_type not in {item.delivery_type, 'Both'}:
            error = 'نوع التدريب لا يتوافق مع البرنامج.'
        elif item.target_count <= 0 or (
                item.source_type == 'CentralInitiative' and item.groups_count <= 0):
            error = 'راجع العدد المستهدف وعدد مجموعات المبادرة المركزية.'
        elif item.source_type == 'Need' and (
                not links or sum(link.allocated_count or 0 for link in links) != item.target_count):
            error = 'اربط الاحتياجات ووزع العدد المستهدف بالكامل.'
        elif any(link.need.proposed_program_id != item.program_id
                 or (item.program.category_id and link.need.category_id != item.program.category_id)
                 for link in links):
            error = 'راجع توافق البرنامج وتصنيفه مع الاحتياجات المرتبطة.'
        elif item.source_type == 'CentralInitiative' and (
                links or not item.initiative_reason.strip()):
            error = 'المبادرة المركزية تتطلب مبررًا ولا ترتبط باحتياجات.'
        elif ((item.period_from and not plan.start_date <= item.period_from <= plan.end_date)
              or (item.period_to and not plan.start_date <= item.period_to <= plan.end_date)
              or (item.period_from and item.period_to and item.period_to < item.period_from)):
            error = 'راجع فترة البند داخل فترة الخطة.'
        if error:
            return f'البند «{item.title}»: {error}'
    return None


def snapshot_plan(plan, reason, actor=None):
    if plan.versions.filter(version_no=plan.version_no).exists():
        return None
    plan_items = list(plan.items.select_related('program', 'initiative_settings').prefetch_related(
        'need_links__need', 'units', 'jobs'))
    execution = TrainingPlanItem.execution_metrics(plan_items)
    items = []
    for item in plan_items:
        need_links = list(item.need_links.all())
        snapshot_item = {
            'title': item.title, 'program': str(item.program) if item.program else '',
            'source_type': item.source_type,
            'period_from': item.period_from.isoformat() if item.period_from else None,
            'period_to': item.period_to.isoformat() if item.period_to else None,
            'estimated_cost': str(item.estimated_cost) if item.estimated_cost is not None else None,
            'notes': item.notes,
            'needs': [
                {'code': link.need.code, 'title': link.need.title, 'allocated': link.allocated_count}
                for link in need_links
            ],
            'units': [unit.name for unit in item.units.all()],
            'jobs': [job.name for job in item.jobs.all()],
        }
        if item.source_type == 'CentralInitiative':
            snapshot_item.update({
                'delivery_type': item.delivery_type,
                'target_count': item.target_count,
                'groups_count': item.groups_count,
                'priority': item.priority,
            })
        items.append(snapshot_item)
    create_kwargs = dict(
        plan=plan, version_no=plan.version_no, change_reason=reason[:300],
        status=plan.get_status_display(), name=plan.name,
        snapshot={
            'name': plan.name, 'year': plan.year,
            'start_date': plan.start_date.isoformat(), 'end_date': plan.end_date.isoformat(),
            'estimated_budget': str(plan.estimated_budget) if plan.estimated_budget is not None else None,
            'objectives_notes': plan.objectives_notes, 'items': items,
        },
    )
    if actor is not None:
        create_kwargs['created_by'] = actor
    return TrainingPlanVersion.objects.create(**create_kwargs)


def _need_allocations(request, item=None, item_program=None):
    """يقرأ الاحتياجات المختارة وأعدادها المخصصة من POST مع التحقق الكامل.

    بند الخطة الواحد يجمع احتياجات من نفس التصنيف ونفس البرنامج فقط؛ ويكون
    العدد المستهدف مجموع الأعداد الموزعة، والوحدات المستهدفة اتحاد وحدات
    الاحتياجات المرتبطة.
    """
    raw_need_ids = request.POST.getlist('need')
    if any(not value.isascii() or not value.isdigit() or int(value) <= 0
           for value in raw_need_ids):
        messages.error(request, 'اختيار الاحتياجات غير صالح؛ أعد اختيارها.')
        return None
    need_ids = list(dict.fromkeys(int(value) for value in raw_need_ids))
    allocations = {}
    for need_id in need_ids:
        raw = request.POST.get(f'alloc_{need_id}', '').strip()
        try:
            count = int(raw)
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            messages.error(request, 'حدد عددًا موجبًا لكل احتياج مرتبط بالبند.')
            return None
        allocations[need_id] = count
    needs_query = TrainingNeed.objects.filter(pk__in=need_ids)
    scope = training_need_scope_q(request.user)
    if scope is not None:
        needs_query = needs_query.filter(scope)
    needs = {need.pk: need for need in needs_query.select_for_update()}
    if len(needs) != len(need_ids):
        messages.error(request, 'أحد الاحتياجات المرتبطة غير موجود.')
        return None

    shared_program_id = None
    if need_ids:
        categories = {need.category_id for need in needs.values()}
        programs = {need.proposed_program_id for need in needs.values()}
        if None in categories:
            missing = '، '.join(sorted(n.code for n in needs.values() if not n.category_id))
            messages.error(request, f'احتياجات بلا تصنيف: {missing}. حدّد التصنيف قبل ربطها بالخطة.')
            return None
        if None in programs:
            missing = '، '.join(sorted(n.code for n in needs.values() if not n.proposed_program_id))
            messages.error(request, f'احتياجات بلا برنامج: {missing}. حدّد البرنامج قبل ربطها بالخطة.')
            return None
        if len(categories) > 1:
            messages.error(request, 'لا يمكن جمع احتياجات من تصنيفات مختلفة في بند واحد.')
            return None
        if len(programs) > 1:
            messages.error(request, 'لا يمكن جمع احتياجات من برامج مختلفة في بند واحد.')
            return None
        program_rows = {
            row['pk']: row for row in TrainingProgram.objects.filter(pk__in=programs)
            .values('pk', 'category_id', 'status')
        }
        if len(program_rows) != len(programs):
            messages.error(request, 'أحد برامج الاحتياجات المرتبطة غير موجود.')
            return None
        mismatched = [
            need for need in needs.values()
            if program_rows[need.proposed_program_id]['category_id']
            and program_rows[need.proposed_program_id]['category_id'] != need.category_id
        ]
        if mismatched:
            messages.error(
                request,
                'تصنيف برنامج الاحتياج لا يطابق تصنيف الاحتياج: '
                + '، '.join(sorted(need.code for need in mismatched)) + '.')
            return None
        shared_program_id = programs.pop()
        if item_program is not None and item_program.pk != shared_program_id:
            messages.error(request, 'برنامج البند يجب أن يطابق برنامج الاحتياجات المرتبطة.')
            return None
        if program_rows[shared_program_id]['status'] != Statuses.APPROVED:
            messages.error(request, 'برنامج الاحتياجات المرتبطة يجب أن يكون معتمدًا.')
            return None

    if request.POST.get('source_type') != 'CentralInitiative' and not need_ids:
        messages.error(request, 'اختر احتياجًا واحدًا على الأقل لتكوين البند.')
        return None
    links = PlanItemNeed.objects.filter(need_id__in=need_ids)
    if item is not None:
        links = links.exclude(plan_item=item)
    used = {row['need_id']: row['total'] or 0 for row in
            links.values('need_id').annotate(total=Sum('allocated_count'))}
    for need_id, count in allocations.items():
        need = needs[need_id]
        if need.status not in NEED_ALLOCATABLE:
            messages.error(request, f'الاحتياج «{need.title}» يجب اعتماده قبل إضافته للخطة.')
            return None
        cap = need.allocation_cap
        if used.get(need_id, 0) + count > cap:
            remaining = max(0, cap - used.get(need_id, 0))
            messages.error(request, f'إجمالي الأعداد المرتبطة بالاحتياج «{need.title}» يتجاوز المستهدف ({cap})؛ المتبقي {remaining}.')
            return None
    if need_ids:
        allowed_units = {need.org_unit_code for need in needs.values()}
        active_units = list(OrgUnit.objects.filter(
            code__in=allowed_units, is_active=True).values_list('pk', 'code'))
        if {code for _, code in active_units} != allowed_units:
            messages.error(request, 'تأكد من أن وحدات الاحتياجات المرتبطة مفعلة في الهيكل التنظيمي.')
            return None
        unit_ids = [pk for pk, _ in active_units]
    else:
        raw_codes = (request.POST.get('unit_codes') or '').strip()
        if raw_codes:
            try:
                codes = json.loads(raw_codes)
                if not isinstance(codes, list) or any(
                        not isinstance(code, str) or not code.strip() for code in codes):
                    raise ValueError
                submitted_codes = {
                    code.strip() for code in codes
                }
            except (TypeError, ValueError):
                submitted_codes = set()
                messages.error(request, 'تعذر قراءة الوحدات المستهدفة؛ أعد اختيارها.')
                return None
            active_codes = set(OrgUnit.objects.filter(
                code__in=submitted_codes, is_active=True).values_list('code', flat=True))
            if submitted_codes != active_codes:
                messages.error(request, 'تأكد من أن الوحدات المستهدفة مفعلة في الهيكل التنظيمي.')
                return None
            unit_ids = list(OrgUnit.objects.filter(
                code__in=submitted_codes).values_list('pk', flat=True))
        else:
            unit_ids = [int(v) for v in request.POST.getlist('units') if v.isdigit()]
            active_ids = set(OrgUnit.objects.filter(
                pk__in=unit_ids, is_active=True).values_list('pk', flat=True))
            if set(unit_ids) != active_ids:
                messages.error(request, 'تأكد من أن الوحدات المستهدفة مفعلة في الهيكل التنظيمي.')
                return None
    submitted_jobs = sorted({
        int(v) for v in request.POST.getlist('jobs') if v.isdigit()
    })
    allowed_jobs = set()
    if need_ids:
        allowed_jobs = set(JobTitle.objects.filter(needs__pk__in=need_ids)
                           .values_list('pk', flat=True))
    if allowed_jobs:
        # الوظائف المستهدفة تُشتق من الاحتياجات المرتبطة ولا تُقبل يدويًا.
        job_ids = sorted(allowed_jobs)
    else:
        # لا وظائف في الاحتياجات (أو مصدر مركزي): يُسمح بالاختيار اليدوي.
        job_ids = submitted_jobs
        if job_ids:
            valid_jobs = set(JobTitle.objects.filter(
                pk__in=job_ids, is_active=True).values_list('pk', flat=True))
            if set(job_ids) != valid_jobs:
                messages.error(request, 'إحدى الوظائف المستهدفة غير متاحة أو غير مفعلة.')
                return None
    return allocations, unit_ids, job_ids, shared_program_id


def _sync_linked_needs(need_ids):
    TrainingNeed.sync_execution_statuses(set(need_ids))


def _linked_need_scope(need_ids):
    """الوحدات والوظائف المسموحة لبند بعد ربط الاحتياجات المحددة."""
    need_ids = list(need_ids)
    unit_codes = set(TrainingNeed.objects.filter(pk__in=need_ids)
                     .values_list('org_unit_code', flat=True))
    unit_ids = list(OrgUnit.objects.filter(
        code__in=unit_codes, is_active=True).values_list('pk', flat=True))
    job_ids = set(JobTitle.objects.filter(needs__pk__in=need_ids)
                  .values_list('pk', flat=True))
    return unit_ids, job_ids


def _save_item_links(item, allocations, unit_ids, job_ids):
    previous_ids = set(PlanItemNeed.objects.filter(plan_item=item)
                       .values_list('need_id', flat=True))
    PlanItemNeed.objects.filter(plan_item=item).delete()
    for need_id, count in allocations.items():
        PlanItemNeed.objects.create(plan_item=item, need_id=need_id, allocated_count=count)
    item.units.set(unit_ids)
    item.jobs.set(job_ids)
    _sync_linked_needs(previous_ids | set(allocations))


def _refresh_plan_budget(plan):
    plan.estimated_budget = sum((i.estimated_cost or 0) for i in plan.items.all())
    plan.save(update_fields=['estimated_budget', 'updated_at'])


class PlanListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'الخطط-التدريبية'
    table_export_title = 'الخطط التدريبية'
    table_audit_entity = 'TrainingPlan'
    table_search_fields = ['code', 'name', 'objectives_notes']
    table_columns = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('name', 'الخطة', sort_field='name'),
        Column('year', 'السنة', filter='select', align='end', sort_field='year'),
        Column('start_date', 'من', filter='none', align='end', sort_field='start_date'),
        Column('end_date', 'إلى', filter='none', align='end', sort_field='end_date'),
        Column('items', 'البنود', filter='none', align='end', export=lambda o: len(o.items.all())),
        Column('target', 'المستهدف', filter='none', align='end',
               export=lambda o: o.totals_from_items(o.items.all())['target']),
        Column('completed', 'استكملوا', filter='none', align='end',
               export=lambda o: o.totals_from_items(o.items.all())['completed']),
        Column('budget', 'الميزانية', filter='none', align='end', export=lambda o: o.estimated_budget or 0),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        queryset = scoped_plans(self.request.user).prefetch_related('items')
        return queryset.order_by('-year', 'name')

    def get_row_url(self, obj):
        return reverse('training:plan_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        actions = [{'label': 'فتح', 'icon': 'eye', 'url': reverse('training:plan_detail', args=[obj.pk])}]
        if (self.request.user.has_cap(Caps.TRAINING_PLANS)
                and obj.status not in {Statuses.PENDING_APPROVAL, Statuses.CLOSED}):
            actions.append({'label': 'تعديل', 'icon': 'edit', 'modal': True,
                            'url': reverse('training:plan_edit', args=[obj.pk])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='الخطط التدريبية', page_subtitle='إعداد الخطط ومتابعة تنفيذها وميزانياتها',
            page_icon='calendar', create_url=reverse('training:plan_create'),
            can_create=self.request.user.has_cap(Caps.TRAINING_PLANS),
            ready_needs_url=reverse('training:needs') + '?tab=reviewed&f_status=Approved',
        )
        return context


class PlanCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_PLANS
    model = TrainingPlan
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return plan_form_class()

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', module='training', entity='TrainingPlan',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, f'تم إنشاء الخطة {self.object.code}. أضف بنودها من شاشة الخطة.')
        return response

    def get_success_url(self):
        return reverse('training:plan_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.request.breadcrumb_chain = [
            {'label': 'الخطط التدريبية', 'url': reverse('training:plans')},
            {'label': 'خطة تدريبية جديدة'},
        ]
        context.update(page_title='خطة تدريبية جديدة', page_subtitle='بيانات الخطة الأساسية ثم بنودها',
                       page_icon='calendar', back_url=reverse('training:plans'))
        return context


class PlanUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_PLANS
    model = TrainingPlan
    template_name = 'training/model_form.html'
    context_object_name = 'object'

    def get_form_class(self):
        return plan_form_class()

    def get_queryset(self):
        return scoped_plans(self.request.user)

    def form_valid(self, form):
        plan = self.object
        if plan.status in {Statuses.PENDING_APPROVAL, Statuses.CLOSED}:
            form.add_error(None, 'لا يمكن تعديل الخطة في حالتها الحالية.')
            return self.form_invalid(form)
        reason = form.data.get('change_reason', '').strip()
        with transaction.atomic():
            plan = TrainingPlan.objects.select_for_update().get(pk=plan.pk)
            if plan.status in {Statuses.PENDING_APPROVAL, Statuses.CLOSED}:
                form.add_error(None, 'لا يمكن تعديل الخطة في حالتها الحالية.')
                return self.form_invalid(form)
            if plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS} and not reason:
                form.add_error(None, 'سبب التغيير مطلوب عند تعديل خطة معتمدة.')
                return self.form_invalid(form)
            start = form.cleaned_data['start_date']
            end = form.cleaned_data['end_date']
            events = TrainingEvent.objects.filter(plan_item__plan=plan)
            if (events.filter(start_date__lt=start).exists()
                    or events.filter(end_date__gt=end).exists()):
                form.add_error(None, 'فترة الخطة الجديدة لا تشمل جميع الأحداث المرتبطة بها.')
                return self.form_invalid(form)
            items = plan.items.all()
            if any((item.period_from and item.period_from < start)
                   or (item.period_to and item.period_to > end) for item in items):
                form.add_error(None, 'فترة الخطة الجديدة لا تشمل جميع فترات بنودها.')
                return self.form_invalid(form)
            if plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS}:
                snapshot_plan(plan, reason, self.request.user)
                form.instance.version_no = plan.version_no + 1
                form.instance.status = Statuses.DRAFT
            response = super().form_valid(form)
            audit(actor=self.request.user, action='Update', module='training', entity='TrainingPlan',
                  entity_id=self.object.pk, details=self.object.name, request=self.request)
            messages.success(self.request, 'تم تحديث الخطة.')
            return response

    def get_success_url(self):
        return reverse('training:plan_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.request.breadcrumb_chain = [
            {'label': 'الخطط التدريبية', 'url': reverse('training:plans')},
            {'label': self.object.name, 'url': reverse('training:plan_detail', args=[self.object.pk])},
            {'label': 'تعديل الخطة'},
        ]
        show_reason = self.object.status in {Statuses.APPROVED, Statuses.IN_PROGRESS}
        context.update(page_title='تعديل الخطة', page_subtitle=str(self.object), page_icon='calendar',
                       back_url=reverse('training:plan_detail', args=[self.object.pk]),
                       show_change_reason=show_reason,
                       can_edit_header=show_reason or self.object.status in PLAN_ITEMS_EDITABLE)
        return context


class PlanDetailView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/plan_detail.html'

    def get_plan(self):
        plan = get_object_or_404(
            TrainingPlan.objects.prefetch_related(
                Prefetch('items', queryset=(
                    TrainingPlanItem.objects.select_related('program', 'initiative_settings')
                    .prefetch_related('need_links__need', 'units', 'jobs', 'events')
                    .order_by('sort_order', 'created_at', 'pk')
                )),
                Prefetch('versions', queryset=TrainingPlanVersion.objects.order_by('-version_no', '-pk')),
            ),
            pk=self.kwargs['pk'],
        )
        if not plan_in_scope(self.request.user, plan):
            raise PermissionDenied('هذه الخطة خارج نطاق صلاحيتك التنظيمية.')
        return plan

    def get_context_data(self, **kwargs):
        plan = self.get_plan()
        self.request.breadcrumb_chain = [
            {'label': 'الخطط التدريبية', 'url': reverse('training:plans')},
            {'label': plan.name},
        ]
        plan_items = list(plan.items.all())
        metrics = TrainingPlanItem.execution_metrics(plan_items)
        items = []
        for item in plan_items:
            stats = metrics[item.pk]
            checks, completeness = item_checks_for(item)
            need_links = list(item.need_links.all())
            events = list(item.events.all())
            remaining_target = max(0, item.target_count - sum(
                event.target_count for event in events if event.status != Statuses.CANCELLED))
            group_category_id = next(
                (link.need.category_id for link in need_links if link.need.category_id), '')
            items.append({
                'item': item, 'stats': stats, 'checks': checks, 'completeness': completeness,
                'execution': round(stats['completed'] / item.target_count * 100, 1) if item.target_count else 0,
                'groups_count': (
                    stats['groups'] if item.source_type == 'Need' else item.groups_count
                ),
                'need_links': [
                    {'need': link.need, 'allocated_count': link.allocated_count}
                    for link in need_links
                ],
                'group_category_id': group_category_id,
                'events': events, 'remaining_target': remaining_target,
                'edit_json': json.dumps({
                    'program': item.program_id, 'title': item.title,
                    'delivery_type': item.delivery_type, 'target_count': item.target_count,
                    'groups_count': item.groups_count, 'priority': item.priority,
                    'period_from': item.period_from.isoformat() if item.period_from else '',
                    'period_to': item.period_to.isoformat() if item.period_to else '',
                    'estimated_cost': str(item.estimated_cost or ''), 'notes': item.notes,
                    'source_type': item.source_type, 'initiative_reason': item.initiative_reason,
                    'units': [u.code for u in item.units.all()],
                    'jobs': [j.pk for j in item.jobs.all()],
                    'needs': {link.need_id: link.allocated_count or 0 for link in item.need_links.all()},
                    'has_events': stats['active_events'] > 0,
                }, ensure_ascii=False),
            })
        editable = plan.status in PLAN_ITEMS_EDITABLE
        can_edit_items = (editable
                          and self.request.user.has_cap(Caps.TRAINING_PLANS))
        # لوحة الاحتياجات تُعرض في كل الحالات — في الخطط المقفلة تكون للعرض فقط
        need_pool = need_pool_for(self.request.user, plan)
        pool_stats = pool_stats_for(need_pool)
        totals = {
            'completed': sum(row['stats']['completed'] for row in items),
            'passed': sum(row['stats']['passed'] for row in items),
            'actual': sum((row['stats']['actual'] for row in items), 0),
            'target': sum(item.target_count for item in plan_items),
            'budget': sum((item.estimated_cost or 0) for item in plan_items),
        }
        readiness = (round(sum(row['completeness'] for row in items) / len(items))
                     if items else 0)
        complete_items = sum(1 for row in items if all(check['ok'] for check in row['checks']))
        linked_needs = sum(len(row['need_links']) for row in items)
        execution_progress = (round(totals['completed'] / totals['target'] * 100, 1)
                              if totals['target'] else 0)
        context = super().get_context_data(**kwargs)
        context.update(
            plan=plan, items=items, totals=totals, need_pool=need_pool,
            pool_stats=pool_stats, readiness=readiness, priority_choices=PRIORITY_CHOICES,
            complete_items=complete_items, linked_needs=linked_needs,
            execution_progress=execution_progress,
            show_execution=plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS, Statuses.CLOSED},
            state_note=plan_state_note(plan),
            plan_start=plan.start_date.isoformat(), plan_end=plan.end_date.isoformat(),
            page_title=f'الخطة {plan.name}',
            page_subtitle=f'سنة {plan.year} · {plan.get_status_display()}',
            page_icon='calendar',
            can_approve_now=(self.request.user.has_cap(Caps.TRAINING_APPROVE)
                             and plan.status in {Statuses.PENDING_APPROVAL, Statuses.APPROVED, Statuses.IN_PROGRESS}
                        and not TrainingEvent.objects.filter(plan_item__plan=plan).exclude(
                            status=Statuses.CANCELLED).exists()),
            can_edit_items=can_edit_items,
            can_edit_plan=(self.request.user.has_cap(Caps.TRAINING_PLANS)
                           and plan.status not in {Statuses.PENDING_APPROVAL, Statuses.CLOSED}),
            can_delete=(editable and not any(row['stats']['events'] for row in items)
                        and self.request.user.has_cap(Caps.TRAINING_PLANS)),
            can_duplicate=self.request.user.has_cap(Caps.TRAINING_PLANS),
            plan_versions=list(plan.versions.all()),
            can_submit=(self.request.user.has_cap(Caps.TRAINING_PLANS) and editable),
            can_return=(self.request.user.has_cap(Caps.TRAINING_APPROVE)
                        and plan.status in {Statuses.PENDING_APPROVAL, Statuses.APPROVED, Statuses.IN_PROGRESS}
                        and not TrainingEvent.objects.filter(plan_item__plan=plan).exclude(
                            status=Statuses.CANCELLED).exists()),
            can_close=(self.request.user.has_cap(Caps.TRAINING_APPROVE)
                       and plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS}),
            can_create_events=(self.request.user.has_cap(Caps.TRAINING_EVENTS)
                               and plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS}),
            programs=(TrainingProgram.objects.filter(status=Statuses.APPROVED)
                      .prefetch_related('target_jobs', 'material_versions')),
            jobs=JobTitle.objects.filter(
                Q(is_active=True) | Q(needs__pk__in=[card['need'].pk for card in need_pool])
            ).distinct(),
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        plan = get_object_or_404(TrainingPlan.objects.select_for_update(), pk=pk)
        if not plan_in_scope(request.user, plan):
            raise PermissionDenied('هذه الخطة خارج نطاق صلاحيتك التنظيمية.')
        action = request.POST.get('action', '')
        if action in {'add-item', 'edit-item'}:
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if plan.status not in PLAN_ITEMS_EDITABLE:
                messages.error(request, 'لا يمكن تعديل بنود الخطة بعد إرسالها للاعتماد.')
                return redirect('training:plan_detail', pk=plan.pk)
            item_id = request.POST.get('item') if action == 'edit-item' else None
            if action == 'edit-item' and (not item_id or not item_id.isascii()
                                           or not item_id.isdigit()):
                messages.error(request, 'حدد بندًا صالحًا للتعديل.')
                return redirect('training:plan_detail', pk=plan.pk)
            item = get_object_or_404(TrainingPlanItem, pk=item_id, plan=plan) if item_id else None
            source_type = request.POST.get('source_type', 'Need')
            form = plan_item_form_class()(request.POST, instance=item)
            if source_type != 'CentralInitiative':
                for field_name in ('delivery_type', 'target_count', 'groups_count', 'priority'):
                    form.fields[field_name].required = False
            if not form.is_valid():
                messages.error(request, 'تعذر حفظ البند: ' + ' '.join(
                    str(error) for errors in form.errors.values() for error in errors))
            else:
                if source_type == 'CentralInitiative' and request.POST.getlist('need'):
                    messages.error(request, 'بند المبادرة المركزية لا يرتبط باحتياجات — اختر مصدر «من احتياجات» للربط.')
                    return redirect('training:plan_detail', pk=plan.pk)
                with transaction.atomic():
                    plan = TrainingPlan.objects.select_for_update().get(pk=plan.pk)
                    if plan.status not in PLAN_ITEMS_EDITABLE:
                        messages.error(request, 'لا يمكن تعديل بنود الخطة بعد إرسالها للاعتماد.')
                        return redirect('training:plan_detail', pk=plan.pk)
                    if item:
                        item = (TrainingPlanItem.objects.select_for_update()
                                .select_related('program').get(pk=item.pk))
                        if item.events.exclude(status=Statuses.CANCELLED).exists():
                            if source_type != item.source_type:
                                messages.error(request, 'لا يمكن تغيير مصدر بند مرتبط بأحداث تدريبية.')
                                return redirect('training:plan_detail', pk=plan.pk)
                            immutable_fields = ('period_from', 'period_to')
                            if source_type == 'CentralInitiative':
                                immutable_fields += ('target_count', 'groups_count', 'delivery_type')
                            program = form.cleaned_data.get('program')
                            if ((source_type == 'CentralInitiative'
                                 and (program.pk if program else None) != item.program_id)
                                    or any(form.cleaned_data[field] != getattr(item, field)
                                           for field in immutable_fields)):
                                messages.error(request, 'لا يمكن تغيير البرنامج أو بيانات التنفيذ لبند مرتبط بأحداث.')
                                return redirect('training:plan_detail', pk=plan.pk)
                    data = form.cleaned_data
                    if any(value and not plan.start_date <= value <= plan.end_date
                           for value in (data['period_from'], data['period_to'])):
                        messages.error(request, 'تواريخ البند يجب أن تقع داخل فترة الخطة.')
                        return redirect('training:plan_detail', pk=plan.pk)
                    allocations = _need_allocations(
                        request, item, item_program=form.cleaned_data.get('program'))
                    if allocations is None:
                        return redirect('training:plan_detail', pk=plan.pk)
                    allocations, unit_ids, job_ids, shared_program_id = allocations
                    if source_type != 'CentralInitiative' and not (data.get('title') or '').strip():
                        data['title'] = (
                            TrainingNeed.objects.filter(pk__in=allocations)
                            .order_by('code').values_list('title', flat=True).first() or ''
                        ).strip()
                        if not data['title']:
                            messages.error(request, 'تعذر تحديد عنوان البند؛ أدخل عنوانًا صريحًا.')
                            return redirect('training:plan_detail', pk=plan.pk)
                    if item and item.events.exclude(status=Statuses.CANCELLED).exists():
                        current = {link.need_id: link.allocated_count for link in item.need_links.all()}
                        if current != allocations:
                            messages.error(request, 'لا يمكن تغيير الاحتياجات المرتبطة أو توزيع أعدادها لبند مرتبط بأحداث تدريبية.')
                            return redirect('training:plan_detail', pk=plan.pk)
                        if source_type != 'CentralInitiative' and shared_program_id != item.program_id:
                            messages.error(request, 'لا يمكن تغيير برنامج بند مرتبط بأحداث تدريبية.')
                            return redirect('training:plan_detail', pk=plan.pk)
                    saved = form.save(commit=False)
                    # cleaned_data قد يُعاد بناؤه داخل ModelForm، لذا نثبّت العنوان المشتق هنا.
                    saved.title = data.get('title') or saved.title
                    saved.plan = plan
                    if shared_program_id and not saved.program_id:
                        saved.program_id = shared_program_id
                    if source_type != 'CentralInitiative':
                        if not allocations or not saved.program_id:
                            messages.error(request, 'اختر احتياجات مرتبطة ببرنامج معتمد.')
                            return redirect('training:plan_detail', pk=plan.pk)
                    if item is None and not saved.sort_order:
                        saved.sort_order = (
                            TrainingPlanItem.objects.filter(plan=plan)
                            .aggregate(top=Max('sort_order'))['top'] or 0
                        ) + 1
                    saved.save()
                    if source_type == 'CentralInitiative':
                        PlanItemInitiativeSettings.objects.update_or_create(
                            plan_item=saved,
                            defaults={
                                'delivery_type': data['delivery_type'],
                                'target_count': data['target_count'],
                                'groups_count': data['groups_count'],
                                'priority': data['priority'],
                            },
                        )
                    else:
                        PlanItemInitiativeSettings.objects.filter(plan_item=saved).delete()
                    _save_item_links(saved, allocations, unit_ids, job_ids)
                    _refresh_plan_budget(plan)
                    audit(actor=request.user,
                          action='Create' if item is None else 'Update', module='training',
                          entity='TrainingPlanItem', entity_id=saved.pk,
                          details=f'{plan.code}: {saved.title}', request=request)
                messages.success(request, 'تم حفظ بند الخطة.' if item else 'تم إضافة بند الخطة.')
        elif action == 'delete-item':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if plan.status not in PLAN_ITEMS_EDITABLE:
                messages.error(request, 'لا يمكن حذف بند من خطة بعد إرسالها للاعتماد.')
            else:
                item = get_object_or_404(TrainingPlanItem, pk=request.POST.get('item'), plan=plan)
                if item.events.exclude(status=Statuses.CANCELLED).exists():
                    messages.error(request, 'لا يمكن حذف بند مرتبط بأحداث تدريبية.')
                else:
                    title = item.title
                    item_id = item.pk
                    need_ids = set(
                        PlanItemNeed.objects.filter(plan_item=item)
                        .values_list('need_id', flat=True)
                    )
                    with transaction.atomic():
                        snapshot_plan(plan, f'قبل حذف البند: {title}', request.user)
                        for event in item.events.filter(status=Statuses.CANCELLED):
                            EventStateHistory.objects.create(
                                event=event, from_status=event.status, to_status=event.status,
                                actor=request.user.username,
                                reason=f'حذف بند الخطة {plan.code}: {title}. المصدر محفوظ في إصدارات الخطة.'[:500])
                        item.delete()
                        _sync_linked_needs(need_ids)
                    _refresh_plan_budget(plan)
                    audit(actor=request.user, action='Delete', module='training',
                          entity='TrainingPlanItem', entity_id=item_id,
                          details=f'{plan.code}: {title}', request=request)
                    messages.success(request, 'تم حذف البند.')
        elif action == 'unlink-need':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if plan.status not in PLAN_ITEMS_EDITABLE:
                messages.error(request, 'لا يمكن تعديل بنود الخطة بعد إرسالها للاعتماد.')
            else:
                item = get_object_or_404(TrainingPlanItem, pk=request.POST.get('item'), plan=plan)
                need_id = request.POST.get('need')
                link = PlanItemNeed.objects.filter(plan_item=item, need_id=need_id).first()
                if item.events.exclude(status=Statuses.CANCELLED).exists():
                    messages.error(request, 'لا يمكن تغيير الاحتياجات المرتبطة لبند مرتبط بأحداث تدريبية.')
                elif link is None:
                    messages.error(request, 'الاحتياج غير مرتبط بهذا البند.')
                elif (item.source_type == 'Need'
                      and not item.need_links.exclude(pk=link.pk).exists()):
                    messages.error(
                        request,
                        'لا يمكن فصل الاحتياج الأخير عن بند مصدره «من احتياجات»؛ '
                        'احذف البند أو أضف احتياجًا آخر قبل الفصل.')
                else:
                    need_code = link.need.code
                    unlinked_need_id = link.need_id
                    with transaction.atomic():
                        link.delete()
                        remaining_ids = list(
                            item.need_links.values_list('need_id', flat=True))
                        unit_ids, allowed_job_ids = _linked_need_scope(remaining_ids)
                        item.units.set(unit_ids)
                        item.jobs.set(item.jobs.filter(pk__in=allowed_job_ids))
                        _sync_linked_needs([unlinked_need_id])
                        _refresh_plan_budget(plan)
                    audit(actor=request.user, action='Update', module='training',
                          entity='TrainingPlanItem', entity_id=item.pk,
                          details=f'{plan.code}: فصل الاحتياج {need_code} من «{item.title}»',
                          request=request)
                    messages.success(request, f'تم فصل الاحتياج {need_code} عن البند.')
        elif action == 'reorder-items':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            wants_json = request.headers.get('x-requested-with') == 'XMLHttpRequest'
            if plan.status not in PLAN_ITEMS_EDITABLE:
                if wants_json:
                    return JsonResponse(
                        {'ok': False, 'error': 'لا يمكن ترتيب بنود خطة بعد إرسالها للاعتماد.'},
                        status=400)
                messages.error(request, 'لا يمكن ترتيب بنود خطة بعد إرسالها للاعتماد.')
            else:
                order = [int(value) for value in request.POST.get('order', '').split(',')
                         if value.isdigit()]
                item_ids = set(TrainingPlanItem.objects.filter(plan=plan)
                               .values_list('pk', flat=True))
                if len(order) != len(item_ids) or set(order) != item_ids:
                    if wants_json:
                        return JsonResponse(
                            {'ok': False, 'error': 'ترتيب البنود غير مكتمل؛ أعد تحميل الصفحة.'},
                            status=400)
                    messages.error(request, 'ترتيب البنود غير مكتمل؛ أعد تحميل الصفحة.')
                else:
                    with transaction.atomic():
                        for index, item_id in enumerate(order, 1):
                            TrainingPlanItem.objects.filter(pk=item_id, plan=plan).update(
                                sort_order=index)
                    audit(actor=request.user, action='Reorder', module='training',
                          entity='TrainingPlan', entity_id=plan.pk, details=plan.code,
                          request=request)
                    if wants_json:
                        return JsonResponse({'ok': True})
                    messages.success(request, 'تم حفظ ترتيب البنود.')
            if wants_json:
                return JsonResponse({'ok': False}, status=400)
        elif action == 'delete':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if plan.status not in PLAN_ITEMS_EDITABLE:
                messages.error(request, 'لا يمكن حذف خطة بعد إرسالها للاعتماد.')
            elif TrainingEvent.objects.filter(plan_item__plan=plan).exists():
                messages.error(request, 'لا يمكن حذف خطة مرتبطة بأحداث تدريبية.')
            else:
                plan_id = plan.pk
                need_ids = set(PlanItemNeed.objects.filter(plan_item__plan=plan)
                               .values_list('need_id', flat=True))
                with transaction.atomic():
                    plan.delete()
                    _sync_linked_needs(need_ids)
                complete_notifications('TrainingPlan', plan_id)
                audit(actor=request.user, action='Delete', module='training', entity='TrainingPlan',
                      entity_id=plan_id, details=f'{plan.code}: {plan.name}', request=request)
                messages.success(request, f'تم حذف الخطة {plan.code}.')
                return redirect('training:plans')
        elif action == 'submit':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            if plan.status not in {Statuses.DRAFT, Statuses.RETURNED}:
                messages.error(request, 'الخطة ليست في حالة تسمح بالإرسال للاعتماد.')
            elif error := plan_submission_error(plan):
                messages.error(request, error)
            else:
                plan.status = Statuses.PENDING_APPROVAL
                plan.return_reason = ''
                plan.save(update_fields=['status', 'return_reason'])
                complete_notifications('TrainingPlan', plan.pk)
                notify_role('ApprovalOfficer', f'خطة تدريبية بانتظار الاعتماد: {plan.name}',
                            f'{plan.code} · سنة {plan.year}',
                            reverse('training:plan_detail', args=[plan.pk]), category='Action',
                            module='training', subject_type='TrainingPlan', subject_id=plan.pk,
                            required_action='اعتماد الخطة')
                audit(actor=request.user, action='PlanSubmitted', module='training',
                      entity='TrainingPlan', entity_id=plan.pk, details=plan.code, request=request)
                messages.success(request, 'تم إرسال الخطة للاعتماد.')
        elif action == 'approve':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied
            if plan.status != Statuses.PENDING_APPROVAL:
                messages.error(request, 'أرسل الخطة للاعتماد أولًا؛ لا يمكن اعتمادها من حالة مسودة.')
            elif error := plan_submission_error(plan):
                messages.error(request, error)
            else:
                with transaction.atomic():
                    links = list(PlanItemNeed.objects.filter(plan_item__plan=plan)
                                 .select_related('need'))
                    need_ids = sorted({link.need_id for link in links})
                    locked_needs = {
                        need.pk: need for need in TrainingNeed.objects.select_for_update()
                        .filter(pk__in=need_ids)
                    }
                    allocated = {
                        row['need_id']: row['total'] or 0
                        for row in PlanItemNeed.objects.filter(need_id__in=need_ids)
                        .values('need_id').annotate(total=Sum('allocated_count'))
                    }
                    invalid = [
                        locked_needs.get(link.need_id) for link in links
                        if link.need_id not in locked_needs
                        or locked_needs[link.need_id].status not in NEED_ALLOCATABLE
                        or not link.allocated_count
                        or allocated.get(link.need_id, 0) > locked_needs[link.need_id].allocation_cap
                    ]
                    if invalid:
                        messages.error(request, 'راجع الاحتياجات المرتبطة بالخطة؛ بعضها غير معتمد أو تجاوز العدد المعتمد.')
                        return redirect('training:plan_detail', pk=plan.pk)
                    plan.status = Statuses.APPROVED
                    plan.return_reason = ''
                    plan.save(update_fields=['status', 'return_reason'])
                    snapshot_plan(plan, 'اعتماد الخطة', request.user)
                    converted = TrainingNeed.objects.filter(
                        pk__in=need_ids, status=Statuses.APPROVED)
                    converted.update(status=Statuses.NEED_CONVERTED)
                    complete_notifications('TrainingPlan', plan.pk)
                    for need_id in need_ids:
                        complete_notifications('TrainingNeed', need_id)
                    if plan.created_by_id and plan.created_by.is_active:
                        notify(plan.created_by, f'اعتماد خطة تدريبية: {plan.name}',
                               f'تم اعتماد الخطة {plan.code}.',
                               reverse('training:plan_detail', args=[plan.pk]), category='Info',
                               module='training', subject_type='TrainingPlan', subject_id=plan.pk,
                               actor_username=request.user.username)
                    audit(actor=request.user, action='PlanApproved', module='training', entity='TrainingPlan',
                          entity_id=plan.pk, details=plan.code, request=request)
                messages.success(request, 'تم اعتماد الخطة.')
        elif action == 'return':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied
            reason = request.POST.get('reason', '').strip()
            if plan.status not in {Statuses.PENDING_APPROVAL, Statuses.APPROVED, Statuses.IN_PROGRESS}:
                messages.error(request, 'لا يمكن إرجاع الخطة في حالتها الحالية.')
            elif TrainingEvent.objects.filter(plan_item__plan=plan).exclude(status=Statuses.CANCELLED).exists():
                messages.error(request, 'ألغِ الأحداث المرتبطة قبل إعادة الخطة للتعديل؛ لا يمكن إلغاء حدث له تنفيذ فعلي.')
            elif not reason:
                messages.error(request, 'سبب الإرجاع مطلوب.')
            else:
                snapshot_plan(plan, reason, request.user)
                plan.version_no += 1
                plan.save(update_fields=['version_no'])
                plan.status = Statuses.RETURNED
                plan.return_reason = reason
                plan.save(update_fields=['status', 'return_reason'])
                complete_notifications('TrainingPlan', plan.pk)
                notify_role('TrainingPlanner', f'إرجاع خطة للتعديل: {plan.name}',
                            f'{plan.code} · {reason}',
                            reverse('training:plan_detail', args=[plan.pk]), category='Action',
                            module='training', subject_type='TrainingPlan', subject_id=plan.pk,
                            required_action='تعديل الخطة وإعادة إرسالها')
                audit(actor=request.user, action='PlanReturned', module='training',
                      entity='TrainingPlan', entity_id=plan.pk, details=f'{plan.code}: {reason}',
                      request=request, severity='warning')
                messages.success(request, 'تم إرجاع الخطة للتعديل.')
        elif action == 'close':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied
            if plan.status not in {Statuses.APPROVED, Statuses.IN_PROGRESS}:
                messages.error(request, 'لا يمكن إغلاق الخطة في حالتها الحالية.')
            elif TrainingEvent.objects.filter(plan_item__plan=plan).exclude(
                    status__in={Statuses.CLOSED, Statuses.CANCELLED}).exists():
                messages.error(request, 'أغلق الأحداث المرتبطة أو ألغها قبل إغلاق الخطة.')
            else:
                plan.status = Statuses.CLOSED
                plan.save(update_fields=['status'])
                audit(actor=request.user, action='PlanClosed', module='training',
                      entity='TrainingPlan', entity_id=plan.pk, details=plan.code, request=request)
                messages.success(request, 'تم إغلاق الخطة.')
        elif action == 'duplicate':
            if not request.user.has_cap(Caps.TRAINING_PLANS):
                raise PermissionDenied
            with transaction.atomic():
                source_items = list(
                    plan.items.select_related('initiative_settings')
                    .prefetch_related('need_links__need', 'units', 'jobs')
                    .order_by('sort_order', 'created_at', 'pk'))
                new_plan = TrainingPlan.objects.create(
                    name=f'{plan.name} — نسخة', year=plan.year,
                    start_date=plan.start_date, end_date=plan.end_date,
                    estimated_budget=plan.estimated_budget,
                    objectives_notes=plan.objectives_notes,
                    status=Statuses.DRAFT, created_by=request.user,
                )
                skipped_links = 0
                for src in source_items:
                    new_item = TrainingPlanItem.objects.create(
                        plan=new_plan, program=src.program, title=src.title,
                        period_from=src.period_from, period_to=src.period_to,
                        estimated_cost=src.estimated_cost, source_type=src.source_type,
                        initiative_reason=src.initiative_reason, notes=src.notes,
                        sort_order=src.sort_order,
                    )
                    if src.source_type == 'CentralInitiative':
                        PlanItemInitiativeSettings.objects.create(
                            plan_item=new_item, delivery_type=src.delivery_type,
                            target_count=src.target_count, groups_count=src.groups_count,
                            priority=src.priority,
                        )
                    new_item.units.set(src.units.all())
                    new_item.jobs.set(src.jobs.all())
                    src_links = list(src.need_links.all())
                    # النسخة هي هيكل جديد؛ نسخ التخصيصات يحجز الأعداد مرتين.
                    skipped_links += len(src_links)
                _refresh_plan_budget(new_plan)
                audit(actor=request.user, action='Duplicate', module='training',
                      entity='TrainingPlan', entity_id=new_plan.pk,
                      details=f'{plan.code} → {new_plan.code}', request=request)
            if skipped_links:
                messages.warning(request, f'تم إنشاء النسخة {new_plan.code} كمسودة دون تخصيصات الاحتياجات. اربط الاحتياجات المتاحة قبل الإرسال للاعتماد.')
            else:
                messages.success(request, f'تم إنشاء نسخة مسودة {new_plan.code} من الخطة.')
            return redirect('training:plan_detail', pk=new_plan.pk)
        return redirect('training:plan_detail', pk=plan.pk)


class PlanNeedPoolView(CapabilityRequiredMixin, TemplateView):
    """endpoint لتحميل بطاقات الاحتياجات بشكل كسول — يُستدعى بـ AJAX من صفحة الخطة.

    يُعيد JSON يحتوي على بيانات البطاقات كاملة مع pagination بسيط:
      ?offset=0&limit=100&q=...&priority=High
    التصفية والترتيب تتم server-side حتى يعمل البحث على الكامل لا على الصفحة المحمّلة.
    """

    capability = Caps.TRAINING_VIEW

    def get(self, request, pk):
        plan = get_object_or_404(TrainingPlan, pk=pk)
        if not plan_in_scope(request.user, plan):
            raise PermissionDenied

        try:
            offset = max(0, int(request.GET.get('offset', 0)))
            limit = min(200, max(1, int(request.GET.get('limit', 100))))
        except (TypeError, ValueError):
            offset, limit = 0, 100

        q = request.GET.get('q', '').strip().lower()
        priority_filter = request.GET.get('priority', '').strip()

        cards = need_pool_for(request.user, plan)

        # تصفية server-side
        if q:
            cards = [c for c in cards if q in c['search_text']]
        if priority_filter and priority_filter != 'all':
            cards = [c for c in cards if c['priority'] == priority_filter]

        total = len(cards)
        page = cards[offset:offset + limit]

        return JsonResponse({
            'total': total,
            'offset': offset,
            'limit': limit,
            'has_more': offset + limit < total,
            'cards': [
                {
                    'id': c['need'].pk,
                    'code': c['need'].code,
                    'title': c['need'].title,
                    'org_unit_name': c['need'].org_unit_name,
                    'org_unit_code': c['need'].org_unit_code,
                    'program_id': c['need'].proposed_program_id or '',
                    'program_name': c['need'].proposed_program.name if c['need'].proposed_program_id else '',
                    'cap': c['cap'],
                    'allocated': c['allocated'],
                    'plan_allocated': c['plan_allocated'],
                    'remaining': c['remaining'],
                    'linked': c['linked'],
                    'percent': c['percent'],
                    'priority': c['priority'],
                    'priority_label': c['priority_label'],
                    'category_id': c['category_id'] or '',
                    'category_name': c['need'].category.name if c['need'].category_id else '',
                    'missing_data': c['missing_data'],
                    'job_ids': c['job_ids'],
                    'search_text': c['search_text'],
                }
                for c in page
            ],
            'stats': pool_stats_for(cards) if offset == 0 else None,
        })



class PlanPdfView(CapabilityRequiredMixin, View):
    """طباعة الخطة التدريبية PDF — بنودها واحتياجاتها ووحداتها كوثيقة معتمدة."""

    capability = Caps.TRAINING_VIEW

    def get(self, request, pk):
        plan = get_object_or_404(
            TrainingPlan.objects.prefetch_related(
                Prefetch('items', queryset=(
                    TrainingPlanItem.objects.select_related('program')
                    .prefetch_related('need_links__need', 'units', 'jobs')
                    .order_by('sort_order', 'created_at', 'pk')
                )),
            ),
            pk=pk,
        )
        if not plan_in_scope(request.user, plan):
            raise PermissionDenied('هذه الخطة خارج نطاق صلاحيتك التنظيمية.')
        audit(actor=request.user, action='PlanPrinted', module='training',
              entity='TrainingPlan', entity_id=plan.pk, details=plan.code, request=request)
        items = list(plan.items.select_related('program', 'initiative_settings'))
        execution = TrainingPlanItem.execution_metrics(items)
        sections = []
        if plan.objectives_notes:
            sections.append({'heading': 'الأهداف والملاحظات',
                             'paragraphs': [plan.objectives_notes]})
        sections.append({'heading': 'بنود الخطة', 'table': {
            'headers': ['#', 'البند', 'البرنامج', 'الفترة', 'المستهدف', 'المجموعات',
                        'النوع', 'الأولوية', 'التكلفة التقديرية'],
            'rows': [[
                index, item.title,
                item.program.name if item.program else '—',
                (f'{item.period_from:%d/%m/%Y} — {item.period_to:%d/%m/%Y}'
                 if item.period_from and item.period_to else '—'),
                item.target_count,
                execution[item.pk]['groups'] if item.source_type == 'Need' else item.groups_count,
                ('يحدد عند التنفيذ'
                 if (item.source_type == 'Need' and item.program
                     and item.program.allowed_delivery_type == 'Both')
                 else item.get_delivery_type_display()),
                item.get_priority_display(),
                item.estimated_cost if item.estimated_cost is not None else '—',
            ] for index, item in enumerate(items, 1)],
        }})
        need_rows = []
        for item in items:
            for link in item.need_links.all():
                need_rows.append([
                    link.need.code, link.need.title,
                    item.title, link.allocated_count or '—',
                ])
        if need_rows:
            sections.append({'heading': 'الاحتياجات المرتبطة', 'table': {
                'headers': ['كود الاحتياج', 'عنوان الاحتياج', 'البند', 'العدد المخصص'],
                'rows': need_rows,
            }})
        return pdf_response(
            filename=f'خطة-{plan.code}.pdf',
            title=f'الخطة التدريبية: {plan.name}',
            subtitle=f'{plan.code} · سنة {plan.year} · {plan.get_status_display()}',
            meta=[
                ('الفترة', f'{plan.start_date:%d/%m/%Y} — {plan.end_date:%d/%m/%Y}'),
                ('عدد البنود', str(len(items))),
                ('إجمالي المستهدف', str(sum(i.target_count for i in items))),
                ('الميزانية التقديرية',
                 str(plan.estimated_budget) if plan.estimated_budget is not None else '—'),
            ],
            sections=sections,
            generated_by=user_display_name(request.user),
        )
