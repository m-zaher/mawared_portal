import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import ClassVar

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views import View
from django.views.generic import CreateView, TemplateView
from reportlab.lib.units import mm

from accounts.models import Employee
from accounts.permissions import CapabilityRequiredMixin, Caps
from core import pdf as pdf_core
from core.barcode import code128_bars
from core.pdf import pdf_datetime
from core.services import audit
from core.table import Column, TableMixin

from ..access import event_in_scope, scoped_events
from ..forms import build_model_form
from ..models import (
    AttendanceRecord,
    EvaluationAnswer,
    EvaluationPaperForm,
    EvaluationQuestion,
    EvaluationQuestionGroup,
    EvaluationResponse,
    EvaluationTemplate,
    EvaluationTemplateVersion,
    EventEvaluationLink,
    NameOf,
    Statuses,
    TrainingEvent,
)
from .masters import ModalFormMixin

# حالات الحضور التي تجيز تقييم الحدث — الغياب والاعتذار لا يجيزان الرد.
ATTENDED_STATUSES = ('Present', 'Partial')


def _questions_snapshot(template):
    questions = (template.questions.filter(archived=False)
                 .select_related('group').order_by('sort_order', 'id'))
    return {
        'groups': [{'id': group.pk, 'title': group.title, 'sort_order': group.sort_order}
                   for group in template.question_groups.all()],
        'questions': [{'id': item.pk, 'text': item.text, 'answer_type': item.answer_type,
                       'options': item.options, 'min': str(item.min_value) if item.min_value is not None else '',
                       'max': str(item.max_value) if item.max_value is not None else '', 'sort_order': item.sort_order,
                       'group_id': item.group_id, 'group': item.group.title if item.group else ''}
                      for item in questions],
    }


def _version_matches(template, version):
    """يتحقق أن الإصدار المحفوظ يطابق الحالة الحالية للأسئلة وبيانات الاستبيان."""
    if version is None:
        return False
    snapshot = version.questions_snapshot or {}
    current = _questions_snapshot(template)
    return (
        snapshot.get('questions') == current['questions']
        and snapshot.get('groups') == current['groups']
        and version.name == template.name
        and version.type == template.type
        and version.audience == template.audience
        and version.available_from == template.available_from
        and version.description == template.description
        and version.status == template.status
    )


@transaction.atomic
def pin_template_version(template, actor):
    """يثبّت إصدارًا مطابقًا لحالة النموذج الحالية على رابط التقييم."""
    EvaluationTemplate.objects.select_for_update().get(pk=template.pk)
    version = template.versions.order_by('-version_no').first()
    if _version_matches(template, version):
        return version
    return publish_template_version(template, actor, 'مزامنة إصدار الاستبيان', force=True)


SCALE_OPTIONS = ('ممتاز', 'جيد جدًا', 'جيد', 'متوسط', 'ضعيف')


def _normalized_option(text):
    """يهمل التشكيل والتطويل عند مقارنة خيارات مقياس التقييم."""
    return re.sub(r'[ـً-ٰٟ]', '', str(text)).strip()


def _scale_score(options, raw):
    """يعيد القيمة الرقمية للخيار إن كانت المجموعة كلها هي مقياس التقييم الخماسي."""
    scale = {_normalized_option(option): len(SCALE_OPTIONS) - index
             for index, option in enumerate(SCALE_OPTIONS)}
    if {_normalized_option(option) for option in options} != set(scale):
        return None
    return Decimal(scale[_normalized_option(raw)])


def question_options(raw):
    raw = (raw or '').strip()
    if raw.startswith('['):
        try:
            values = json.loads(raw)
        except (ValueError, TypeError):
            raise ValidationError('صيغة الاختيارات غير صحيحة.')
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ValidationError('الاختيارات يجب أن تكون قائمة نصوص.')
    else:
        values = re.split(r'[\n\r,،]+', raw)
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


class EvaluationQuestionForm(forms.ModelForm):
    class Meta:
        model = EvaluationQuestion
        fields: ClassVar[list[str]] = ['text', 'answer_type', 'group', 'options', 'min_value', 'max_value', 'sort_order']

    def __init__(self, *args, template, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['group'].queryset = template.question_groups.all()
        self.fields['options'].help_text = 'أضف كل اختيار في سطر مستقل.'
        self.fields['options'].widget = forms.HiddenInput()
        self.option_values = self._option_values()
        for name, field in self.fields.items():
            if name != 'options':
                field.widget.attrs['class'] = 'select' if isinstance(field.widget, forms.Select) else 'input'

    def _option_values(self):
        raw = self.data.get('options') if self.is_bound else self.instance.options
        try:
            return question_options(raw)
        except ValidationError:
            return []

    def clean(self):
        data = super().clean()
        if data.get('answer_type') == 'Choice':
            options = question_options(data.get('options'))
            if len(options) < 2 or any(len(value) > 200 for value in options):
                self.add_error('options', 'أدخل خيارين مختلفين على الأقل؛ الحد الأقصى للخيار 200 حرف.')
        if data.get('answer_type') == 'Number':
            low, high = data.get('min_value'), data.get('max_value')
            if low is not None and high is not None and low > high:
                self.add_error('max_value', 'أعلى قيمة يجب ألا تقل عن أدنى قيمة.')
        else:
            data['min_value'] = data['max_value'] = None
        if data.get('answer_type') != 'Choice':
            data['options'] = ''
        return data


def version_questions(template, version=None):
    """يعيد بناء أسئلة إصدار محفوظ من نسخته المجمّدة دون الاعتماد على الأسئلة الحالية."""
    if version is None:
        return list(template.questions.filter(archived=False)
                    .select_related('group').order_by('sort_order', 'id'))
    snapshot = version.questions_snapshot or {}
    group_ids = {item.get('title'): item.get('id') for item in snapshot.get('groups', [])}
    frozen = []
    for item in snapshot.get('questions', []):
        question = EvaluationQuestion(
            template=template, text=item.get('text', ''), answer_type=item.get('answer_type', 'Number'),
            options=item.get('options', ''),
        )
        question.pk = item.get('id')
        question.sort_order = item.get('sort_order', 0)
        question.group_id = item.get('group_id', group_ids.get(item.get('group')))
        question.min_value = Decimal(item['min']) if item.get('min') not in (None, '') else None
        question.max_value = Decimal(item['max']) if item.get('max') not in (None, '') else None
        frozen.append(question)
    return frozen


def grouped_template_questions(template, version=None):
    """أسئلة النموذج مجمعة حسب المجموعات مع قائمة الاختيارات الجاهزة."""
    questions = version_questions(template, version)
    for question in questions:
        try:
            question.option_list = question_options(question.options)
        except ValidationError:
            question.option_list = []
        question.scored_options = ([(int(_scale_score(question.option_list, option)), option)
                                     for option in question.option_list]
                                    if _question_scale(question) else [])
    if version is None:
        groups = list(template.question_groups.order_by('sort_order'))
    else:
        groups = [SimpleNamespace(pk=item.get('id'), title=item.get('title', ''),
                                  sort_order=item.get('sort_order', 0))
                  for item in (version.questions_snapshot or {}).get('groups', [])]
    grouped = [{'group': group,
                'questions': [q for q in questions if q.group_id == group.pk]}
               for group in groups]
    group_ids = {group.pk for group in groups}
    loose = [q for q in questions if not q.group_id or q.group_id not in group_ids]
    if loose:
        grouped.append({'group': None, 'questions': loose})
    return grouped


def localize_group(template, group):
    """ينشئ نسخة من مجموعة مشتركة قبل تعديلها حتى لا تتأثر الاستبيانات الأخرى."""
    if group.templates.count() <= 1:
        return group
    clone = EvaluationQuestionGroup.objects.create(title=group.title, sort_order=group.sort_order)
    template.question_groups.add(clone)
    template.questions.filter(group=group).update(group=clone)
    template.question_groups.remove(group)
    return clone


def move_ordered(queryset, item, step):
    """يحرّك عنصرًا خطوة واحدة لأعلى/أسفل ويعيد ترقيم الترتيب بالتسلسل."""
    items = list(queryset.order_by('sort_order', 'id'))
    ids = [row.pk for row in items]
    if item.pk not in ids:
        return False
    index = ids.index(item.pk)
    target = index + step
    if target < 0 or target >= len(items):
        return False
    items[index], items[target] = items[target], items[index]
    for order, row in enumerate(items, start=1):
        if row.sort_order != order:
            row.sort_order = order
            row.save(update_fields=['sort_order'])
    return True


def validated_answers(data, template, version=None):
    """يحفظ إجابات q_<question.pk> من الطلب كـ EvaluationAnswer للنموذج المعطى."""
    answers = []
    for question in version_questions(template, version):
        raw = data.get(f'q_{question.pk}', '').strip()
        if not raw:
            continue
        values = {}
        if question.answer_type == 'Number':
            try:
                values['number_value'] = Decimal(raw)
            except (InvalidOperation, ValueError):
                raise ValidationError(f'{question.text}: أدخل رقمًا صحيحًا.')
            value = values['number_value']
            if (not value.is_finite() or abs(value) >= Decimal(1000000)
                    or value != value.quantize(Decimal('0.01'))):
                raise ValidationError(f'{question.text}: أدخل رقمًا صالحًا بمنزلتين عشريتين كحد أقصى.')
            if ((question.min_value is not None and value < question.min_value)
                    or (question.max_value is not None and value > question.max_value)):
                raise ValidationError(f'{question.text}: الإجابة خارج الحدود المحددة.')
        elif question.answer_type == 'Choice':
            options = question_options(question.options)
            if raw not in options or len(raw) > 200:
                raise ValidationError(f'{question.text}: اختر إحدى الإجابات المتاحة.')
            values['option_value'] = raw
            score = _scale_score(options, raw)
            if score is not None:
                values['number_value'] = score
        else:
            if len(raw) > 1000 or (question.answer_type == 'YesNo' and raw not in {'نعم', 'لا'}):
                raise ValidationError(f'{question.text}: الإجابة غير صالحة.')
            values['text_value'] = raw
        answers.append(EvaluationAnswer(question=question, **values))
    if not answers:
        raise ValidationError('أجب على سؤال واحد على الأقل قبل الحفظ.')
    return answers


def save_template_answers(request, template, response, answers=None):
    answers = validated_answers(request.POST, template) if answers is None else answers
    for answer in answers:
        answer.response = response
    EvaluationAnswer.objects.bulk_create(answers)
    return len(answers)


def scoped_evaluation_responses(user):
    """استجابات التقييم المرئية للمستخدم: الكل للمشرفين، والنطاق التنظيمي للمختصين، وردوده هو فقط لغيرهم."""
    queryset = EvaluationResponse.objects.select_related('template', 'event', 'group')
    if not (user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE)):
        if user.has_any(Caps.TRAINING_REPORTS, Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT):
            queryset = queryset.filter(event__in=scoped_events(user))
        else:
            queryset = queryset.filter(responded_by=user.username)
    return queryset


def _attendance_groups(file_numbers):
    """يعيد أول مجموعة حضرها كل ملف في كل حدث — أساس أهلية التقييم."""
    files = {number for number in file_numbers if number}
    if not files:
        return {}
    records = (AttendanceRecord.objects.filter(
        employee_file_number__in=files, status__in=ATTENDED_STATUSES,
    ).exclude(sheet__group__status=Statuses.CANCELLED)
        .select_related('sheet__group').order_by('pk'))
    groups = {}
    for record in records:
        groups.setdefault(record.sheet.group.event_id, record.sheet.group)
    return groups


def _attendance_group(event_id, files):
    """مجموعة الحضور الأولى لملف/ملفات في حدث محدد."""
    files = {number for number in files if number}
    if not files:
        return None
    record = (AttendanceRecord.objects.filter(
        employee_file_number__in=files, status__in=ATTENDED_STATUSES,
        sheet__group__event_id=event_id,
    ).exclude(sheet__group__status=Statuses.CANCELLED)
        .select_related('sheet__group').order_by('pk').first())
    return record.sheet.group if record else None


def _response_subject(template, event, group):
    """يحدد موضوع التقييم — ما يُقيَّم — حسب نوع الاستبيان وليس هوية المُقيِّم."""
    kind = template.type or 'Program'
    if kind == 'Trainer' and group is not None:
        names, files = [], []
        for assignment in group.trainers.select_related('trainer'):
            name = (assignment.trainer_name
                    or (assignment.trainer.full_name if assignment.trainer_id else '')).strip()
            if name and name not in names:
                names.append(name)
                file_number = (assignment.trainer_file_number
                               or (assignment.trainer.file_number if assignment.trainer_id else '')).strip()
                files.append(file_number)
        if names:
            return (files[0] if len(files) == 1 else '', '، '.join(names))
    elif kind == 'Provider' and group is not None and group.external_entity_id:
        return ('', group.external_entity.name)
    elif kind == 'Venue' and group is not None:
        venue = _sheet_venue(group)
        if venue != '—':
            return ('', venue)
    return ('', event.program.name if event is not None and event.program_id else '')


def publish_template_version(template, actor, reason, force=False):
    """ينشر الحالة الحالية للأسئلة كإصدار جديد ويجعل روابط الأحداث تقرأ منه."""
    if not force and not template.event_links.exists():
        return None
    version_no = (template.versions.aggregate(Max('version_no'))['version_no__max'] or 0) + 1
    template.version_no = version_no
    template.save(update_fields=['version_no'])
    version = EvaluationTemplateVersion.objects.create(
        template=template, version_no=version_no,
        created_by=getattr(actor, 'display_name', '') or '',
        change_reason=reason[:400], name=template.name, type=template.type,
        audience=template.audience, available_from=template.available_from,
        description=template.description, status=template.status,
        questions_snapshot=_questions_snapshot(template),
    )
    template.event_links.filter(active=True).update(template_version=version)
    return version


def evaluation_form_class():
    return build_model_form(EvaluationTemplate, [
        'name', 'type', 'audience', 'available_from', 'description',
    ])


class EvaluationTemplateListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'استبيانات-التقييم'
    table_export_title = 'استبيانات التقييم'
    table_audit_entity = 'EvaluationTemplate'
    table_search_fields: ClassVar[list[str]] = ['code', 'name', 'description']
    table_columns: ClassVar[list[Column]] = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('name', 'الاستبيان', sort_field='name'),
        Column('type', 'النوع', filter='select', sort_field='type', export=lambda o: o.get_type_display()),
        Column('audience', 'الجمهور', filter='select', sort_field='audience', export=lambda o: o.get_audience_display()),
        Column('questions', 'الأسئلة', filter='none', align='end',
               export=lambda o: o.questions.filter(archived=False).count()),
        Column('status', 'الحالة', filter='select', sort_field='status',
               export=lambda o: 'مؤرشف' if o.archived else o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        show_archived = self.request.GET.get('archived') == '1'
        return (EvaluationTemplate.objects.filter(archived=show_archived)
                .prefetch_related('questions').order_by('name'))

    def get_row_url(self, obj):
        return reverse('training:evaluation_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        return [{'label': 'فتح', 'icon': 'eye', 'url': reverse('training:evaluation_detail', args=[obj.pk])}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        show_archived = self.request.GET.get('archived') == '1'
        context.update(
            page_title='الاستبيانات المؤرشفة' if show_archived else 'استبيانات التقييم',
            page_subtitle=('استبيانات غير مستخدمة محفوظة للرجوع إليها' if show_archived
                           else 'إدارة استبيانات تقييم البرنامج والمدرب والجهة والأثر'),
            page_icon='star', create_url=reverse('training:evaluation_create'),
            can_create=self.request.user.has_cap(Caps.TRAINING_MASTERS),
            page_actions=[{
                'label': 'الاستبيانات النشطة' if show_archived else 'المؤرشفة',
                'url': reverse('training:evaluations') if show_archived else '?archived=1',
                'icon': 'chevronright' if show_archived else 'layers',
            }],
        )
        return context


class EvaluationTemplateCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_MASTERS
    model = EvaluationTemplate
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return evaluation_form_class()

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', module='training', entity='EvaluationTemplate',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم إنشاء استبيان التقييم.')
        return response

    def get_success_url(self):
        return reverse('training:evaluation_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='استبيان تقييم جديد', page_subtitle='أنشئ الاستبيان ثم أضف أسئلته',
                       page_icon='star', back_url=reverse('training:evaluations'))
        return context


TABS = ('structure', 'links', 'history')


def _optional_datetime(value):
    if not value:
        return None
    parsed = parse_datetime(value)
    if parsed and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _back_tab(request, default='structure'):
    tab = request.POST.get('tab') or request.GET.get('tab') or ''
    return tab if tab in TABS else default


class EvaluationTemplateDetailView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/evaluation_detail.html'

    def get_template_row(self):
        return get_object_or_404(
            EvaluationTemplate.objects.prefetch_related(
                'questions__group', 'question_groups', 'versions'),
            pk=self.kwargs['pk'],
        )

    def get_context_data(self, **kwargs):
        template = self.get_template_row()
        context = super().get_context_data(**kwargs)
        questions = list(template.questions.filter(archived=False)
                         .select_related('group').order_by('sort_order', 'id'))
        for question in questions:
            try:
                question.option_list = question_options(question.options)
            except ValidationError:
                question.option_list = []
        edit_question = (template.questions.filter(pk=self.request.GET.get('edit'), archived=False).first()
                         if (self.request.GET.get('edit') or '').isdigit() else None)
        question_blocks = grouped_template_questions(template)
        counter = 0
        for block in question_blocks:
            for question in block['questions']:
                if question.answer_type == 'Text':
                    question.number = None
                else:
                    counter += 1
                    question.number = counter
        tab = self.request.GET.get('tab') or ''
        if tab not in TABS:
            tab = 'structure'
        can_link = self.request.user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_MASTERS)
        links = (template.event_links.select_related('event', 'event__program', 'template_version')
                 .filter(event__in=scoped_events(self.request.user))
                 .order_by('-event__start_date', '-event__code'))
        latest_version_no = template.versions.order_by('-version_no').values_list(
            'version_no', flat=True).first()
        context.update(
            template=template,
            tab=tab,
            questions=questions,
            questions_count=len(questions),
            groups=template.question_groups.order_by('sort_order', 'id'),
            question_blocks=question_blocks,
            links=links,
            link_events=(scoped_events(self.request.user)
                         .order_by('-start_date', '-code')[:200]
                         if can_link else []),
            responses_count=template.responses.count(),
            versions=template.versions.order_by('-version_no')[:50],
            latest_version_no=latest_version_no,
            has_usage=template.event_links.exists() or template.responses.exists(),
            edit_question=edit_question,
            page_title=template.name,
            page_subtitle=f'{template.get_type_display()} · {template.get_audience_display()}',
            page_icon='star',
            can_manage=self.request.user.has_cap(Caps.TRAINING_MASTERS),
            can_link=can_link,
            question_form=EvaluationQuestionForm(template=template, instance=edit_question),
            template_form=evaluation_form_class()(instance=template),
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        template = get_object_or_404(EvaluationTemplate.objects.select_for_update(), pk=pk)
        action = request.POST.get('action', '')
        if action in {'link-add', 'link-update', 'link-delete'}:
            if not request.user.has_any(Caps.TRAINING_EVENTS, Caps.TRAINING_MASTERS):
                raise PermissionDenied
            self._handle_link_action(request, template, action)
            return redirect(f"{reverse('training:evaluation_detail', args=[template.pk])}"
                            f"?tab={_back_tab(request)}")
        if not request.user.has_cap(Caps.TRAINING_MASTERS):
            raise PermissionDenied
        if action == 'reorder-questions':
            # كل عنصر «qid» أو «qid:gid» — gid يحدّث مجموعة السؤال (نقل بين المجموعات)
            ids, assign = [], {}
            for token in (request.POST.get('order') or '').split(','):
                token = token.strip()
                if not token:
                    continue
                if ':' in token:
                    qid, gid = token.split(':', 1)
                    if qid.isdigit() and (gid == 'loose' or gid.isdigit()):
                        ids.append(int(qid))
                        assign[int(qid)] = None if gid == 'loose' else int(gid)
                elif token.isdigit():
                    ids.append(int(token))
            questions = {q.pk: q for q in template.questions.filter(archived=False, pk__in=ids)}
            ordered = [questions[pk] for pk in ids if pk in questions]
            groups = {g.pk: g for g in template.question_groups.all()}
            if len(ordered) == len(ids) == len(questions) and ordered:
                changed = False
                for order, question in enumerate(ordered, start=1):
                    fields = []
                    if question.sort_order != order:
                        question.sort_order = order
                        fields.append('sort_order')
                    if question.pk in assign:
                        gid = assign[question.pk]
                        if gid is None or gid in groups:
                            target = None if gid is None else groups[gid]
                            if question.group_id != (target.pk if target else None):
                                question.group = target
                                fields.append('group')
                    if fields:
                        question.save(update_fields=fields)
                        changed = True
                if changed:
                    publish_template_version(template, request.user, 'إعادة ترتيب الأسئلة')
                    audit(actor=request.user, action='Reorder', module='training',
                          entity='EvaluationQuestion', entity_id=template.pk,
                          details=f'{len(ordered)} سؤال', request=request)
                    messages.success(request, 'تم حفظ الترتيب الجديد للأسئلة.')
        elif action == 'reorder-groups':
            ids = [int(value) for value in (request.POST.get('order') or '').split(',') if value.isdigit()]
            groups = {g.pk: g for g in template.question_groups.filter(pk__in=ids)}
            ordered = [groups[pk] for pk in ids if pk in groups]
            if len(ordered) == len(ids) == len(groups) and ordered:
                changed = False
                for order, group in enumerate(ordered, start=1):
                    if group.sort_order != order:
                        group.sort_order = order
                        group.save(update_fields=['sort_order'])
                        changed = True
                if changed:
                    publish_template_version(template, request.user, 'إعادة ترتيب المجموعات')
                    audit(actor=request.user, action='Reorder', module='training',
                          entity='EvaluationQuestionGroup', entity_id=template.pk,
                          details=f'{len(ordered)} مجموعة', request=request)
                    messages.success(request, 'تم حفظ الترتيب الجديد للمجموعات.')
        elif action == 'update-template':
            form = evaluation_form_class()(request.POST, instance=template)
            if form.is_valid():
                changed = bool(form.changed_data)
                form.save()
                if changed:
                    publish_template_version(template, request.user, 'تعديل بيانات الاستبيان')
                audit(actor=request.user, action='Update', module='training',
                      entity='EvaluationTemplate', entity_id=template.pk,
                      details=template.name, request=request)
                messages.success(request, 'تم حفظ بيانات الاستبيان.')
            else:
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
                context = self.get_context_data()
                context['template_form'] = form
                context['template_form_open'] = True
                return self.render_to_response(context)
        elif action in {'add-question', 'update-question'}:
            question = (get_object_or_404(template.questions.filter(archived=False),
                                          pk=request.POST.get('question'))
                        if action == 'update-question' else EvaluationQuestion(template=template))
            data = request.POST.copy()
            if action == 'add-question' and not data.get('sort_order'):
                data['sort_order'] = (template.questions.filter(archived=False)
                                      .aggregate(Max('sort_order'))['sort_order__max'] or 0) + 1
            form = EvaluationQuestionForm(data, instance=question, template=template)
            if form.is_valid():
                form.save()
                publish_template_version(template, request.user, 'تعديل أسئلة الاستبيان')
                messages.success(request, 'تم حفظ السؤال.')
                audit(actor=request.user, action='Update' if action == 'update-question' else 'Create',
                      module='training', entity='EvaluationQuestion', entity_id=question.pk,
                      details=question.text, request=request)
            else:
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
                context = self.get_context_data()
                context['question_form'] = form
                context['question_form_open'] = True
                return self.render_to_response(context)
        elif action in {'archive-template', 'restore-template', 'delete-template'}:
            if action == 'restore-template':
                template.archived = False
                template.save(update_fields=['archived'])
                messages.success(request, 'تمت استعادة الاستبيان إلى القائمة النشطة.')
                audit(actor=request.user, action='Restore', module='training',
                      entity='EvaluationTemplate', entity_id=template.pk,
                      details=template.name, request=request)
                return redirect('training:evaluation_detail', pk=template.pk)
            if template.event_links.exists() or template.responses.exists():
                messages.error(request, 'لا يمكن أرشفة أو حذف استبيان مرتبط بحدث أو له ردود سابقة.')
                return redirect(f"{reverse('training:evaluation_detail', args=[template.pk])}"
                                f"?tab={_back_tab(request)}")
            if action == 'archive-template':
                template.archived = True
                if template.status == Statuses.APPROVED:
                    template.status = Statuses.STOPPED
                template.save(update_fields=['archived', 'status'])
                audit(actor=request.user, action='Archive', module='training',
                      entity='EvaluationTemplate', entity_id=template.pk,
                      details=template.name, request=request)
                messages.success(request, 'تمت أرشفة الاستبيان غير المستخدم؛ يمكن استعادته من قائمة المؤرشفة.')
                return redirect('training:evaluations')
            label, template_id = template.name, template.pk
            template.delete()
            audit(actor=request.user, action='Delete', module='training',
                  entity='EvaluationTemplate', entity_id=template_id,
                  details=label, request=request, severity='warning')
            messages.success(request, 'تم حذف الاستبيان غير المستخدم نهائيًا.')
            return redirect('training:evaluations')
        elif action == 'copy':
            with transaction.atomic():
                clone = EvaluationTemplate.objects.create(
                    name=template.name[:190] + ' — نسخة', type=template.type, audience=template.audience,
                    description=template.description, created_by=request.user, status=Statuses.DRAFT)
                groups = {}
                for group in template.question_groups.all():
                    groups[group.pk] = EvaluationQuestionGroup.objects.create(title=group.title, sort_order=group.sort_order)
                    clone.question_groups.add(groups[group.pk])
                for question in template.questions.filter(archived=False):
                    EvaluationQuestion.objects.create(
                        template=clone, group=groups.get(question.group_id), text=question.text,
                        answer_type=question.answer_type, options=question.options,
                        min_value=question.min_value, max_value=question.max_value, sort_order=question.sort_order)
            messages.success(request, 'تم إنشاء نسخة مسودة مستقلة؛ يمكنك تعديلها دون التأثير على الاستبيان الأصلي.')
            return redirect('training:evaluation_detail', pk=clone.pk)
        elif action == 'delete-question':
            question = get_object_or_404(EvaluationQuestion, pk=request.POST.get('question'),
                                         template=template, archived=False)
            question.archived = True
            question.save(update_fields=['archived'])
            if not template.questions.filter(archived=False).exists():
                template.status = Statuses.STOPPED
                template.save(update_fields=['status'])
                template.event_links.update(active=False)
                publish_template_version(template, request.user, 'إيقاف الاستبيان لخلوّه من الأسئلة')
                messages.warning(
                    request,
                    'تم حذف آخر سؤال، فأُوقف الاستبيان وأُلغيت إتاحته تلقائيًا. '
                    'أضف سؤالًا ثم فعّله من جديد.')
            else:
                publish_template_version(template, request.user, 'حذف سؤال')
                messages.success(request, 'تم حذف السؤال من الاستبيان مع الاحتفاظ بإجابات الإصدارات السابقة.')
            audit(actor=request.user, action='Delete', module='training', entity='EvaluationQuestion',
                  entity_id=template.pk, details=f'{template.name}: {question.text}', request=request)
        elif action == 'add-group':
            title = request.POST.get('title', '').strip()
            if not title:
                messages.error(request, 'عنوان المجموعة مطلوب.')
            else:
                next_order = template.question_groups.count() + 1
                group = EvaluationQuestionGroup.objects.create(title=title, sort_order=next_order)
                template.question_groups.add(group)
                publish_template_version(template, request.user, 'إضافة مجموعة أسئلة')
                messages.success(request, 'تمت إضافة مجموعة الأسئلة.')
                audit(actor=request.user, action='Create', module='training',
                      entity='EvaluationQuestionGroup', entity_id=group.pk, details=title, request=request)
        elif action == 'update-group':
            group = get_object_or_404(template.question_groups, pk=request.POST.get('group'))
            title = request.POST.get('title', '').strip()
            raw_order = request.POST.get('sort_order')
            try:
                sort_order = max(0, int(raw_order)) if raw_order not in (None, '') else group.sort_order
            except (TypeError, ValueError):
                messages.error(request, 'ترتيب المجموعة يجب أن يكون رقمًا صحيحًا.')
                return redirect(f"{reverse('training:evaluation_detail', args=[template.pk])}"
                                f"?tab={_back_tab(request)}")
            if not title:
                messages.error(request, 'عنوان المجموعة مطلوب.')
            else:
                group = localize_group(template, group)
                changed = group.title != title or group.sort_order != sort_order
                group.title = title
                group.sort_order = sort_order
                group.save()
                if changed:
                    publish_template_version(template, request.user, 'تعديل مجموعة أسئلة')
                messages.success(request, 'تم حفظ مجموعة الأسئلة.')
                audit(actor=request.user, action='Update', module='training',
                      entity='EvaluationQuestionGroup', entity_id=group.pk, details=title, request=request)
        elif action == 'delete-group':
            group = get_object_or_404(template.question_groups, pk=request.POST.get('group'))
            template.question_groups.remove(group)
            template.questions.filter(group=group).update(group=None)
            publish_template_version(template, request.user, 'إزالة مجموعة أسئلة')
            messages.success(request, 'تمت إزالة مجموعة الأسئلة من الاستبيان، وأصبحت أسئلتها بدون مجموعة.')
            audit(actor=request.user, action='Delete', module='training',
                  entity='EvaluationQuestionGroup', entity_id=group.pk,
                  details=f'{template.name}: {group.title}', request=request)
        elif action in {'move-question', 'move-group'}:
            step = -1 if request.POST.get('direction') == 'up' else 1
            if action == 'move-question':
                item = get_object_or_404(template.questions.filter(archived=False),
                                         pk=request.POST.get('item'))
                moved = move_ordered(template.questions.filter(archived=False), item, step)
            else:
                item = get_object_or_404(template.question_groups, pk=request.POST.get('item'))
                moved = move_ordered(template.question_groups, item, step)
            if moved:
                publish_template_version(template, request.user, 'إعادة ترتيب')
                messages.success(request, 'تم تحديث الترتيب.')
        elif action == 'approve':
            if not template.questions.filter(archived=False).exists():
                messages.error(request, 'أضف سؤالًا واحدًا على الأقل قبل اعتماد الاستبيان.')
                return redirect('training:evaluation_detail', pk=template.pk)
            template.status = Statuses.APPROVED
            template.save(update_fields=['status'])
            messages.success(request, 'تم اعتماد الاستبيان.')
            audit(actor=request.user, action='Approve', module='training', entity='EvaluationTemplate',
                  entity_id=template.pk, details=template.name, request=request)
        elif action in {'stop', 'activate'}:
            if action == 'stop' and template.status != Statuses.APPROVED:
                messages.error(request, 'يمكن إيقاف الاستبيانات المعتمدة فقط.')
            elif action == 'activate' and template.status != Statuses.STOPPED:
                messages.error(request, 'يمكن تفعيل الاستبيانات الموقوفة فقط.')
            else:
                template.status = Statuses.STOPPED if action == 'stop' else Statuses.APPROVED
                template.save(update_fields=['status'])
                messages.success(request, 'تم إيقاف الاستبيان.' if action == 'stop'
                                 else 'تم تفعيل الاستبيان.')
                audit(actor=request.user, action=action.title(), module='training',
                      entity='EvaluationTemplate', entity_id=template.pk,
                      details=template.name, request=request)
        return redirect(f"{reverse('training:evaluation_detail', args=[template.pk])}"
                        f"?tab={_back_tab(request)}")

    def _handle_link_action(self, request, template, action):
        """ربط/تعديل/حذف ارتباط الاستبيان بحدث — من جهة الاستبيان."""
        if action == 'link-delete':
            link = get_object_or_404(template.event_links.select_related('event'),
                                     pk=request.POST.get('link') or 0)
            if not event_in_scope(request.user, link.event):
                raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
            if link.paper_forms.exists() or EvaluationResponse.objects.filter(
                    event=link.event, template=template, audience=link.audience).exists():
                link.active = False
                link.save(update_fields=['active'])
                audit(actor=request.user, action='Deactivate', module='training',
                      entity='EventEvaluationLink', entity_id=link.pk,
                      details='إيقاف الإتاحة مع الاحتفاظ بالاستمارات والردود', request=request)
                messages.success(request, 'تم إيقاف الارتباط مع الاحتفاظ بالاستمارات والردود السابقة.')
            else:
                label = f'{link.event.code} · {template.name} · {link.audience}'
                link.delete()
                audit(actor=request.user, action='Delete', module='training',
                      entity='EventEvaluationLink', entity_id=link.pk, details=label, request=request)
                messages.success(request, 'تم حذف الارتباط بالحدث.')
            return
        if action == 'link-update':
            link = get_object_or_404(template.event_links.select_related('event'),
                                     pk=request.POST.get('link') or 0)
            if not event_in_scope(request.user, link.event):
                raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
            opens_at = _optional_datetime(request.POST.get('opens_at'))
            closes_at = _optional_datetime(request.POST.get('closes_at'))
            if opens_at and closes_at and closes_at <= opens_at:
                messages.error(request, 'تاريخ الإغلاق يجب أن يكون بعد تاريخ الفتح.')
                return
            link.opens_at, link.closes_at = opens_at, closes_at
            link.active = request.POST.get('active') == 'on'
            if not link.template_version_id:
                link.template_version = pin_template_version(template, request.user)
            link.save(update_fields=['opens_at', 'closes_at', 'active', 'template_version'])
            audit(actor=request.user, action='Update', module='training',
                  entity='EventEvaluationLink', entity_id=link.pk,
                  details=f'{link.event.code} · {template.name} · {link.audience}', request=request)
            messages.success(request, 'تم تحديث الارتباط.')
            return
        # link-add
        if template.status != Statuses.APPROVED:
            messages.error(request, 'لا يمكن ربط استبيان غير معتمد. اعتمد الاستبيان أولًا.')
            return
        event = get_object_or_404(TrainingEvent, pk=request.POST.get('event') or 0)
        if not event_in_scope(request.user, event):
            raise PermissionDenied('هذا الحدث خارج نطاق صلاحيتك التنظيمية.')
        audience = request.POST.get('audience', 'Trainee')
        if audience not in {'Trainee', 'Manager'}:
            audience = 'Trainee'
        opens_at = _optional_datetime(request.POST.get('opens_at'))
        closes_at = _optional_datetime(request.POST.get('closes_at'))
        if opens_at and closes_at and closes_at <= opens_at:
            messages.error(request, 'تاريخ الإغلاق يجب أن يكون بعد تاريخ الفتح.')
            return
        version = pin_template_version(template, request.user)
        link, created = EventEvaluationLink.objects.get_or_create(
            event=event, template=template, audience=audience,
            defaults={'opens_at': opens_at, 'closes_at': closes_at,
                      'active': request.POST.get('active') == 'on',
                      'template_version': version},
        )
        if not created:
            link.opens_at, link.closes_at = opens_at, closes_at
            link.active = request.POST.get('active') == 'on'
            link.template_version = version
            link.save(update_fields=['opens_at', 'closes_at', 'active', 'template_version'])
            messages.success(request, 'تم تحديث الارتباط الموجود.')
        else:
            messages.success(request, f'تم ربط الاستبيان بالحدث {event.code}.')
        audit(actor=request.user, action='Create' if created else 'Update', module='training',
              entity='EventEvaluationLink', entity_id=link.pk,
              details=f'{event.code} · {template.name} · {audience}', request=request)


class EvaluationResponseListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'ردود-الاستبيانات'
    table_export_title = 'ردود الاستبيانات'
    table_audit_entity = 'EvaluationResponse'
    table_search_fields: ClassVar[list[str]] = ['template__name', 'subject_name', 'responded_by']
    table_columns: ClassVar[list[Column]] = [
        Column('template', 'الاستبيان', filter='select', filter_field='template_id', cast='int',
               sort_field='template__name', export=lambda o: o.template.name),
        Column('event', 'الحدث', filter='none', export=lambda o: o.event.name if o.event else '—'),
        Column('subject_name', 'الموضوع', sort_field='subject_name',
               export=lambda o: o.subject_name or o.subject_file_number or '—'),
        Column('audience', 'الجمهور', filter='select', sort_field='audience',
               export=lambda o: o.get_audience_display()),
        Column('responded_by', 'مسجل الرد', filter='none',
               export=lambda o: 'مخفي' if o.anonymous else o.responded_by),
        Column('responded_at', 'التاريخ', filter='none', align='end', sort_field='responded_at',
               export=lambda o: pdf_datetime(o.responded_at)),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return scoped_evaluation_responses(self.request.user).order_by('-responded_at')

    def get_row_url(self, obj):
        return reverse('training:evaluation_response_detail', args=[obj.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='ردود الاستبيانات',
                       page_subtitle='نتائج استبيانات تقييم البرامج والمدربين والجهات', page_icon='star')
        return context


class EvaluationResponseDetailView(CapabilityRequiredMixin, TemplateView):
    """عرض رد استبيان واحد مع إجاباته مجمعة حسب مجموعات الأسئلة."""

    capability = Caps.TRAINING_VIEW
    template_name = 'training/evaluation_response_detail.html'

    def get_response_row(self):
        return get_object_or_404(
            scoped_evaluation_responses(self.request.user)
            .select_related('template', 'event', 'event__program', 'group',
                            'template_version', 'paper_form'),
            pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        response = self.get_response_row()
        context = super().get_context_data(**kwargs)
        answers = {answer.question_id: answer for answer in response.answers.all()}
        question_blocks = []
        for block in grouped_template_questions(response.template, response.template_version):
            rows = []
            for question in block['questions']:
                answer = answers.get(question.pk)
                if answer is None:
                    continue
                if answer.option_value:
                    value = answer.option_value
                    if answer.number_value is not None:
                        value = f'{value} ({answer.number_value})'
                elif answer.number_value is not None:
                    value = answer.number_value
                else:
                    value = answer.text_value
                rows.append({'question': question, 'answer': answer, 'value': value})
            if rows:
                question_blocks.append({'group': block['group'], 'questions': rows})
        context.update(
            response=response,
            question_blocks=question_blocks,
            page_title=f'رد استبيان: {response.template.name}',
            page_subtitle=(f'{response.event.code if response.event else "—"} · '
                           f'{response.responded_at.strftime("%d/%m/%Y %H:%M")}'),
            page_icon='star',
            back_url=reverse('training:evaluation_responses'),
        )
        return context


class MyEvaluationsView(CapabilityRequiredMixin, TemplateView):
    """استبياناتي: روابط التقييم المتاحة للمتدرب ولمديره المباشر مع حالة الاستجابة."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/my_evaluations.html'

    @staticmethod
    def _status_for(link, responded, now):
        if (link.template_id, link.event_id, link.audience) in responded:
            return 'done'
        if link.template.status != Statuses.APPROVED:
            return 'closed'
        if link.template.available_from and link.template.available_from > timezone.localdate():
            return 'soon'
        if link.opens_at and link.opens_at > now:
            return 'soon'
        if link.closes_at and link.closes_at < now:
            return 'closed'
        return 'open'

    @staticmethod
    def _responded_keys(user, event_ids):
        """مفاتيح (template, event, audience) التي أجاب عليها المستخدم ذاتيًا."""
        return set(EvaluationResponse.objects.filter(
            source='SelfService', event_id__in=event_ids,
            responded_by=user.username,
        ).values_list('template_id', 'event_id', 'audience'))

    def _rows_for(self, links, group_by_event, responded, now):
        rows = []
        for link in links:
            status = self._status_for(link, responded, now)
            rows.append({
                'link': link,
                'group': group_by_event.get(link.event_id),
                'status': status,
                'responded': status == 'done',
                'can_respond': status == 'open',
            })
        return rows

    def get_context_data(self, **kwargs):
        user = self.request.user
        context = super().get_context_data(**kwargs)
        rows = []
        if user.employee_file_number:
            now = timezone.now()

            # الأهلية تتبع الحضور الفعلي لا الترشيح المؤكد.
            trainee_groups = _attendance_groups([user.employee_file_number])
            trainee_links = list(EventEvaluationLink.objects.filter(
                event_id__in=list(trainee_groups), active=True, audience='Trainee',
            ).select_related('event', 'event__program', 'template')
                .order_by('-event__start_date'))

            managed_files = Employee.objects.filter(
                manager_file_number=user.employee_file_number,
            ).values_list('file_number', flat=True)
            manager_groups = _attendance_groups(managed_files)
            manager_links = list(EventEvaluationLink.objects.filter(
                event_id__in=list(manager_groups), active=True, audience='Manager',
            ).select_related('event', 'event__program', 'template')
                .order_by('-event__start_date'))

            event_ids = {link.event_id for link in trainee_links} | {
                link.event_id for link in manager_links}
            responded = self._responded_keys(user, event_ids)
            rows += self._rows_for(trainee_links, trainee_groups, responded, now)
            rows += self._rows_for(manager_links, manager_groups, responded, now)

            rows.sort(key=lambda row: (row['status'] == 'done', -(row['link'].event.start_date.toordinal()
                         if row['link'].event.start_date else 0)))

        context.update(
            page_title='استبياناتي',
            page_subtitle='استبيانات تقييم البرامج التدريبية المتاحة لك حسب حضورك الفعلي أو حضور مرؤوسيك',
            page_icon='award',
            rows=rows,
            pending_count=sum(1 for row in rows if row['status'] == 'open'),
            done_count=sum(1 for row in rows if row['responded']),
        )
        return context


class EvaluationRespondView(CapabilityRequiredMixin, TemplateView):
    """نموذج إجابة استبيان — للمتدرب أو للمدير المباشر — مع التحقق من الاستحقاق."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/evaluate.html'

    def _audience(self):
        audience = (self.request.GET.get('audience')
                    or self.request.POST.get('audience') or 'Trainee')
        return audience if audience in {'Trainee', 'Manager'} else 'Trainee'

    def _attended_group(self, link, audience, user):
        """يعيد مجموعة حدث حضرها المستخدم (أو أحد مرؤوسيه للمدير) — أساس الأهلية."""
        if audience == 'Manager':
            files = Employee.objects.filter(
                manager_file_number=user.employee_file_number,
            ).values_list('file_number', flat=True)
        else:
            files = [user.employee_file_number]
        return _attendance_group(link.event_id, files)

    def get_link(self):
        link = get_object_or_404(
            EventEvaluationLink.objects.select_related('event', 'event__program', 'template'),
            template_id=self.kwargs['template_id'],
            event_id=self.kwargs['event_id'],
            audience=self._audience(),
            active=True,
        )
        user = self.request.user
        if not user.employee_file_number:
            raise PermissionDenied('لا يوجد رقم وظيفي مرتبط بحسابك.')
        group = self._attended_group(link, link.audience, user)
        if group is None:
            raise PermissionDenied('هذا الاستبيان متاح لمن حضر الحدث فعليًا فقط.')
        now = timezone.now()
        if link.opens_at and now < link.opens_at:
            raise PermissionDenied('لم يبدأ وقت الاستبيان بعد.')
        if link.closes_at and now > link.closes_at:
            raise PermissionDenied('انتهى وقت الاستبيان لهذا الحدث.')
        if link.template.status != Statuses.APPROVED:
            raise PermissionDenied('استبيان التقييم غير معتمد.')
        if link.template.available_from and link.template.available_from > timezone.localdate():
            raise PermissionDenied('لم يبدأ تاريخ إتاحة الاستبيان بعد.')
        return link, group

    def get_context_data(self, **kwargs):
        link, group = self.get_link()
        context = super().get_context_data(**kwargs)
        question_groups = grouped_template_questions(link.template, link.template_version)
        # Add question numbering like printed version (skip Text type questions)
        counter = 0
        for block in question_groups:
            for question in block['questions']:
                if question.answer_type == 'Text':
                    question.number = None
                else:
                    counter += 1
                    question.number = counter
        context.update(
            page_title=link.template.name,
            page_subtitle=f'{link.event.code} · {link.event.name}',
            page_icon='award',
            link=link,
            group=group,
            is_manager=link.audience == 'Manager',
            questions=link.template.questions.filter(archived=False),
            question_groups=question_groups,
            back_url=reverse('training:my_evaluations'),
            already_responded=EvaluationResponse.objects.filter(
                source='SelfService', template=link.template, event=link.event,
                responded_by=self.request.user.username, audience=link.audience,
            ).exists(),
        )
        return context

    @transaction.atomic
    def post(self, request, template_id, event_id):
        link, group = self.get_link()
        EventEvaluationLink.objects.select_for_update().get(pk=link.pk)
        try:
            answers = validated_answers(request.POST, link.template, link.template_version)
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
            context = self.get_context_data()
            for block in context['question_groups']:
                for question in block['questions']:
                    question.prefill = request.POST.get(f'q_{question.pk}', '')
            return self.render_to_response(context)
        if EvaluationResponse.objects.filter(
            source='SelfService', template=link.template, event=link.event,
            responded_by=request.user.username, audience=link.audience,
        ).exists():
            messages.info(request, 'سبق إرسال ردك على استبيان هذا الحدث.')
            return redirect('training:my_evaluations')

        subject_file_number, subject_name = _response_subject(link.template, link.event, group)
        anonymous = request.POST.get('anonymous') == 'on' and link.audience == 'Trainee'
        with transaction.atomic():
            response = EvaluationResponse.objects.create(
                template=link.template,
                event=link.event,
                group=group,
                audience=link.audience,
                responded_by=request.user.username,
                subject_file_number=subject_file_number,
                subject_name=subject_name,
                anonymous=anonymous,
                template_version=link.template_version or pin_template_version(link.template, request.user),
            )
            count = save_template_answers(request, link.template, response, answers)
        if not count:
            response.delete()
            messages.error(request, 'أجب على سؤال واحد على الأقل قبل الإرسال.')
            return redirect(
                f"{reverse('training:evaluate', args=[link.template_id, link.event_id])}"
                f"?audience={link.audience}")

        audit(
            actor=request.user, action='Evaluate', module='training', entity='EvaluationResponse',
            entity_id=response.pk, details=f'{link.template.name} · {link.event.code}', request=request,
        )
        messages.success(request, 'تم إرسال ردك على الاستبيان بنجاح. شكرًا لمشاركتك.')
        return redirect('training:my_evaluations')


class EvaluationPreviewView(CapabilityRequiredMixin, TemplateView):
    """معاينة استمارة التقييم — تعرض نفس ملف الـ PDF الذي تُنتجه الطباعة."""

    capability = Caps.TRAINING_VIEW
    template_name = 'training/evaluation_preview.html'

    def get_template_row(self):
        template = get_object_or_404(
            EvaluationTemplate.objects.prefetch_related('questions__group', 'question_groups'),
            pk=self.kwargs['pk'],
        )
        if not self.request.user.has_cap(Caps.TRAINING_MASTERS) and template.status != Statuses.APPROVED:
            raise PermissionDenied('الاستبيان غير معتمد.')
        return template

    def _preview_pdf(self, template):
        """يولّد استمارة معاينة واحدة بنفس كاتب الـ PDF — ببيانات محاكاة قبل الربط."""
        today = timezone.localdate()
        sheet_link = SimpleNamespace(
            template=template, template_version=None,
            event=SimpleNamespace(code='PRV', name='حدث تجريبي',
                                  start_date=today, end_date=today,
                                  program=SimpleNamespace(name='برنامج تدريبي')))
        form = SimpleNamespace(
            code='EVF-00000', group_id=None, group=None, group_name='',
            template_version=None)
        pdf_bytes = _EvalSheetWriter(sheet_link, [form]).build()
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = (
            f'inline; filename="eval-preview-{template.pk}.pdf"')
        response.xframe_options_exempt = True
        response['Content-Security-Policy'] = "frame-ancestors 'self'"
        return response

    def get(self, request, *args, **kwargs):
        template = self.get_template_row()
        if request.GET.get('pdf'):
            return self._preview_pdf(template)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        template = self.get_template_row()
        context = super().get_context_data(**kwargs)
        context.update(
            template=template,
            sheet_pdf_url='?pdf=1',
            page_title=f'معاينة: {template.name}',
            page_subtitle=f'{template.get_type_display()} · {template.get_audience_display()}',
            page_icon='eye',
            back_url=reverse('training:evaluation_detail', args=[template.pk]),
        )
        return context


def paper_groups(user):
    from .operations import accessible_groups
    return accessible_groups(user)


def paper_forms(request):
    forms = EvaluationPaperForm.objects.filter(link__in=paper_links(request.user)).filter(
        Q(group__in=paper_groups(request.user)) | Q(group__isnull=True))
    group_id = request.POST.get('group') or request.GET.get('group')
    if group_id:
        group = get_object_or_404(paper_groups(request.user), pk=group_id if group_id.isdigit() else 0)
        forms = forms.filter(group=group)
    return forms


def paper_links(user, active_only=False):
    """روابط التقييم الورقية ضمن النطاق التنظيمي.

    تتاح إعادة الطباعة وإدخال الردود بعد إغلاق الاستبيان أو إلغاء الربط؛
    ويُقصر إنشاء دفعات جديدة على الروابط النشطة لاستبيان معتمد.
    """
    queryset = EventEvaluationLink.objects.filter(audience='Trainee')
    if active_only:
        queryset = queryset.filter(active=True, template__status=Statuses.APPROVED)
    queryset = queryset.select_related('event', 'event__program', 'template', 'template_version')
    if not (user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE)):
        queryset = queryset.filter(event__in=paper_groups(user).values('event_id'))
    return queryset.order_by('-event__start_date', '-event__code')


class EvaluationPaperBatchCreateView(CapabilityRequiredMixin, View):
    """ينشئ نسخًا ورقية فارغة (بعدد محدد) لمجموعة ثم يفتح معاينة الطباعة."""

    any_capabilities = (Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT)

    @transaction.atomic
    def post(self, request):
        link = get_object_or_404(paper_links(request.user, active_only=True), pk=request.POST.get('link'))
        EventEvaluationLink.objects.select_for_update().get(pk=link.pk)
        group_id = request.POST.get('group') or ''
        back_url = f"{reverse('training:evaluation_paper_print')}?link={link.pk}"
        if group_id.isdigit() and paper_groups(request.user).filter(pk=group_id, event=link.event).exists():
            back_url += f'&group={group_id}'
        try:
            total = int(request.POST.get('count') or 0)
        except ValueError:
            total = 0
        if not 1 <= total <= 200:
            messages.error(request, 'عدد النسخ يجب أن يكون بين 1 و200.')
            return redirect(back_url)
        group = (paper_groups(request.user).filter(event=link.event).exclude(status=Statuses.CANCELLED).filter(pk=int(group_id)).first()
                 if group_id.isdigit() else None)
        if group is None:
            messages.error(request, 'حدد المجموعة التي ستُطبع استماراتها.')
            return redirect(back_url)
        version = link.template_version or pin_template_version(link.template, request.user)
        run_no = (link.paper_forms.aggregate(Max('run_no'))['run_no__max'] or 0) + 1
        for _ in range(total):
            EvaluationPaperForm.objects.create(
                link=link, run_no=run_no, group=group, group_name=group.name, template_version=version,
                printed_by=request.user.username,
            )
        audit(actor=request.user, action='PaperFormsPrinted', module='training',
              entity='EventEvaluationLink', entity_id=link.pk,
              details=f'{link.template.name} · دفعة {run_no} · {total} نسخة · {group.name}',
              request=request)
        messages.success(
            request,
            f'تم إنشاء دفعة {run_no}: {total} نسخة فارغة للمجموعة {group.name} للمعاينة والطباعة.')
        return redirect(
            f"{reverse('training:evaluation_paper_print')}?link={link.pk}&batch={run_no}&group={group.pk}")


def _pdf_clip(text, font, size, width, c):
    """يقص النص ليتناسب مع العرض مع علامة حذف."""
    text = str(text)
    if c.stringWidth(pdf_core.ar(text), font, size) <= width:
        return text
    while text and c.stringWidth(pdf_core.ar(text + '…'), font, size) > width:
        text = text[:-1]
    return text.rstrip() + '…'


def _pdf_wrap(text, font, size, width, c):
    """يلف النص لأسطر تناسب العرض — على النص المنطقي قبل التشكيل."""
    lines, current = [], ''
    for word in str(text).split():
        trial = f'{current} {word}'.strip()
        if not current or c.stringWidth(pdf_core.ar(trial), font, size) <= width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or ['']


def _question_scale(q):
    """يعيد مقياس التقييم الخماسي إن كانت خيارات السؤال مطابقة له تمامًا."""
    if q.answer_type != 'Choice':
        return ()
    options = [str(option).strip() for option in getattr(q, 'option_list', []) if str(option).strip()]
    if len(options) != len(SCALE_OPTIONS):
        return ()
    if ({_normalized_option(option) for option in options}
            != {_normalized_option(option) for option in SCALE_OPTIONS}):
        return ()
    return SCALE_OPTIONS


def _question_inline_options(q):
    """خيارات السؤال التي تُطبع كمربعات اختيار بجانب النص."""
    if q.answer_type == 'YesNo':
        return ['نعم', 'لا']
    return [str(option).strip() for option in getattr(q, 'option_list', []) if str(option).strip()]


def _sheet_group_name(group, group_name):
    return group_name or (group.name if group is not None else '')


def _sheet_delivery_type(group):
    return group.delivery_type if group is not None else ''


def _sheet_period(event, group):
    if group is not None:
        return f'{group.start_date:%Y/%m/%d} — {group.end_date:%Y/%m/%d}'
    return f'{event.start_date:%Y/%m/%d} — {event.end_date:%Y/%m/%d}'


def _sheet_venue(group):
    if group is None:
        return '—'
    if group.hall is not None:
        center = group.hall.center.name if group.hall.center_id else ''
        return f'{center} — {group.hall.name}' if center else group.hall.name
    if group.external_location:
        return group.external_location
    if group.center is not None:
        return group.center.name
    return group.get_delivery_mode_display() or '—'


def _sheet_trainers(group):
    if group is None or group.delivery_type == NameOf.EXTERNAL:
        return ''
    names = []
    for assignment in group.trainers.all():
        name = assignment.trainer_name or (
            assignment.trainer.full_name if assignment.trainer_id else '')
        name = name.strip()
        if name and name not in names:
            names.append(name)
    return '، '.join(names)


class _EvalSheetWriter:
    """يرسم استبيانات التقييم على canvas — كل استبيان يتدفق على صفحات A4 حسب طوله."""

    TOP_FIRST = 29 * mm + 12  # أسفل خط ترويسة الهوية القياسية
    BOTTOM = pdf_core.MARGIN_BOTTOM + 4 * mm
    SCALE_COL = 36
    SCALE_WIDTH = SCALE_COL * len(SCALE_OPTIONS)
    GROUP_HEIGHT = 24
    INLINE_WIDTH = 220

    def __init__(self, link, forms):
        from reportlab.lib import colors

        self.buffer = io.BytesIO()
        self.c = pdf_core.NumberedCanvas(self.buffer, pagesize=pdf_core.A4)
        self.c.number_y = 14 * mm
        self.c.number_size = 7.5
        self.c.setTitle(f'استبيانات تقييم {link.template.name}')
        self.c.setAuthor('بوابة موارد+')
        self.colors = colors
        self.link = link
        self.forms = forms
        self.page_w, self.page_h = pdf_core.A4
        self.right = self.page_w - pdf_core.MARGIN_X
        self.content_w = self.right - pdf_core.MARGIN_X
        self.y = 0.0
        self.started = False
        self.form = None
        self._row_parity = 0

    # ---------- أدوات الصفحة ----------

    def _page(self, first=False):
        if self.started:
            self._footer()
            self.c.showPage()
        self.started = True
        pdf_core.draw_page_header(self.c, self.page_w, self.page_h)
        self.y = self.page_h - self.TOP_FIRST
        if not first:
            self._continuation()

    def _fit(self, height):
        if self.y - height < self.BOTTOM:
            self._page()

    def _footer(self):
        y = 14 * mm
        self.c.setStrokeColor(pdf_core.BORDER)
        self.c.setLineWidth(0.6)
        self.c.line(pdf_core.MARGIN_X, y + 8, self.right, y + 8)
        self.c.setFont(pdf_core.FONT_BOLD, 7.5)
        self.c.setFillColor(pdf_core.MUTED)
        self.c.drawRightString(self.right, y, pdf_core.ar('الإدارة العامة لدعم الموارد البشرية'))
        if self.form is not None:
            self.c.setFont(pdf_core.FONT_REGULAR, 7.5)
            detail = (f'{self.link.event.code} · {self.form.group_name or "—"} · '
                      f'{self.form.code}')
            detail = _pdf_clip(detail, pdf_core.FONT_REGULAR, 7.5,
                               self.page_w / 2 - pdf_core.MARGIN_X - 12, self.c)
            self.c.drawString(pdf_core.MARGIN_X, y, pdf_core.ar(detail))

    def _continuation(self):
        form = self.form
        self.c.setFont(pdf_core.FONT_BOLD, 9.5)
        self.c.setFillColor(pdf_core.DARK)
        title = _pdf_clip(
            f'استبيان تقييم — {self.link.template.name} · {form.code} (تابع)',
            pdf_core.FONT_BOLD, 9.5, self.content_w, self.c)
        self.c.drawRightString(self.right, self.y - 9, pdf_core.ar(title))
        subtitle = self._group_name()
        if subtitle:
            self.c.setFont(pdf_core.FONT_REGULAR, 7.5)
            self.c.setFillColor(pdf_core.MUTED)
            self.c.drawRightString(self.right, self.y - 20, pdf_core.ar(subtitle))
        self.c.setStrokeColor(pdf_core.BORDER)
        self.c.setLineWidth(0.8)
        self.c.line(pdf_core.MARGIN_X, self.y - 26, self.right, self.y - 26)
        self.y -= 34

    # ---------- عناصر الاستبيان ----------

    def _header_band(self):
        h = 44
        y = self.y - h
        self.c.setFillColor(pdf_core.HEAD_BG)
        self.c.roundRect(pdf_core.MARGIN_X, y, self.content_w, h, 3, fill=1, stroke=0)

        _, barcode_w = code128_bars(self.form.code, module=1.0, quiet=8)
        max_w = self.content_w - barcode_w - 30
        title = _pdf_clip(f'استمارة تقييم - {self.link.template.name}',
                          pdf_core.FONT_BOLD, 11.5, max_w, self.c)
        cx = self.page_w / 2
        self.c.setFillColor(pdf_core.DARK)
        self.c.setFont(pdf_core.FONT_BOLD, 11.5)
        self.c.drawCentredString(cx, y + h - 17, pdf_core.ar(title))
        title_w = self.c.stringWidth(pdf_core.ar(title), pdf_core.FONT_BOLD, 11.5)
        rule_w = min(max(title_w, 70), 210)
        self.c.setStrokeColor(pdf_core.ACCENT)
        self.c.setLineWidth(1.1)
        self.c.line(cx - rule_w / 2, y + h - 22.5, cx + rule_w / 2, y + h - 22.5)
        self.c.setFont(pdf_core.FONT_REGULAR, 6.8)
        self.c.setFillColor(pdf_core.MUTED)
        event_label = _pdf_clip(f'{self.link.event.code} · {self.link.event.name}',
                                pdf_core.FONT_REGULAR, 6.8,
                                self.content_w - barcode_w - 14, self.c)
        self.c.drawRightString(self.right - 10, y + 9, pdf_core.ar(event_label))
        self._barcode(pdf_core.MARGIN_X + 10, y + h - 6)
        self.y = y - 10

    def _barcode(self, x, top):
        bars, width = code128_bars(self.form.code, module=1.0, quiet=8)
        bar_h = 20
        self.c.setFillColor(pdf_core.INK)
        for bar_x, bar_w in bars:
            self.c.rect(x + bar_x, top - bar_h, bar_w, bar_h, stroke=0, fill=1)
        self.c.setFont(pdf_core.FONT_REGULAR, 6.8)
        self.c.setFillColor(pdf_core.MUTED)
        self.c.drawCentredString(x + width / 2, top - bar_h - 8, pdf_core.ar(self.form.code))

    def _meta_block(self):
        rows = [
            [('رقم الملف:', None, 0.25), ('الاسم:', None, 0.75)],
            [('مكان العمل (المسار التنظيمي):', None, 1)],
            [('اسم البرنامج التدريبي:', self.link.event.program.name, 0.5),
             ('المجموعة:', self._group_name(), 0.5)],
            [('النوع:', 'type', 0.5), ('تاريخ الانعقاد:', self._period(), 0.5)],
            [('اسم المحاضر:', self._trainers(), 0.5), ('مكان الانعقاد:', self._venue(), 0.5)],
        ]
        row_h = 24
        total_h = row_h * len(rows)
        self._fit(total_h + 2)
        y = self.y
        for index, cells in enumerate(rows):
            row_top = y - index * row_h
            cell_right = self.right
            for position, (label, value, frac) in enumerate(cells):
                cell_w = self.content_w * frac
                self._meta_cell(cell_right, row_top, row_h, cell_w, label, value)
                cell_right -= cell_w
                if position < len(cells) - 1:
                    self.c.setStrokeColor(pdf_core.BORDER)
                    self.c.setLineWidth(0.5)
                    self.c.line(cell_right, row_top, cell_right, row_top - row_h)
            self.c.setStrokeColor(pdf_core.BORDER)
            self.c.setLineWidth(0.5)
            self.c.line(pdf_core.MARGIN_X, row_top - row_h, self.right, row_top - row_h)
        self.c.rect(pdf_core.MARGIN_X, y - total_h, self.content_w, total_h, stroke=1, fill=0)
        self.y = y - total_h - 13

    def _meta_cell(self, right_x, top_y, height, width, label, value):
        if value == 'type':
            baseline = top_y - height + 10
            self._meta_label(right_x - 7, baseline, label)
            label_w = self.c.stringWidth(pdf_core.ar(label), pdf_core.FONT_BOLD, 8.2)
            self._type_boxes(right_x - 7 - label_w - 12, baseline)
            return
        if value is None:
            baseline = top_y - height + 10
            self._meta_label(right_x - 7, baseline, label)
            label_w = self.c.stringWidth(pdf_core.ar(label), pdf_core.FONT_BOLD, 8.2)
            line_right = right_x - 7 - label_w - 10
            self.c.setStrokeColor(pdf_core.DARK)
            self.c.setLineWidth(0.8)
            self.c.line(right_x - width + 8, baseline - 4.5, line_right, baseline - 4.5)
            return
        baseline = top_y - height + 10
        self._meta_label(right_x - 7, baseline, label)
        label_w = self.c.stringWidth(pdf_core.ar(label), pdf_core.FONT_BOLD, 8.2)
        value_right = right_x - 7 - label_w - 10
        display = value or '—'
        clipped = _pdf_clip(display, pdf_core.FONT_BOLD, 8.2,
                            max(value_right - (right_x - width + 8), 20), self.c)
        self.c.setFillColor(pdf_core.INK if value else pdf_core.MUTED)
        self.c.drawRightString(value_right, baseline, pdf_core.ar(clipped))

    def _meta_label(self, right_x, baseline, label):
        self.c.setFont(pdf_core.FONT_BOLD, 8.2)
        self.c.setFillColor(pdf_core.MUTED)
        self.c.drawRightString(right_x, baseline, pdf_core.ar(label))

    def _type_boxes(self, right_x, baseline):
        delivery = self._delivery_type()
        items = [('داخلي', delivery in ('Internal', 'Both')),
                 ('خارجي', delivery in ('External', 'Both'))]
        self.c.setFont(pdf_core.FONT_BOLD, 8.2)
        self.c.setFillColor(pdf_core.INK)
        x = right_x
        for label, checked in items:
            box_x = x - 6
            self.c.setStrokeColor(pdf_core.DARK)
            self.c.setLineWidth(0.8)
            self.c.rect(box_x, baseline - 1, 6, 6, stroke=1, fill=0)
            if checked:
                self.c.setFillColor(pdf_core.DARK)
                self.c.rect(box_x + 1.4, baseline + 0.4, 3.2, 3.2, stroke=0, fill=1)
                self.c.setFillColor(pdf_core.INK)
            x = box_x - 4
            self.c.drawRightString(x, baseline, pdf_core.ar(label))
            x -= self.c.stringWidth(pdf_core.ar(label), pdf_core.FONT_BOLD, 8.2) + 12

    def _group(self):
        if self.form.group_id:
            return self.form.group
        return None

    def _group_name(self):
        return _sheet_group_name(self._group(), self.form.group_name)

    def _delivery_type(self):
        return _sheet_delivery_type(self._group())

    def _period(self):
        return _sheet_period(self.link.event, self._group())

    def _venue(self):
        return _sheet_venue(self._group())

    def _trainers(self):
        return _sheet_trainers(self._group())

    def _group_header(self, group, scale):
        h = self.GROUP_HEIGHT
        y = self.y - h
        self.c.setFillColor(pdf_core.DARK)
        self.c.rect(pdf_core.MARGIN_X, y, self.content_w, h, stroke=0, fill=1)
        title_w = self.content_w - (self.SCALE_WIDTH if scale else 0) - 18
        title = _pdf_clip(group.title, pdf_core.FONT_BOLD, 9.2, title_w, self.c)
        self.c.setFillColor(self.colors.white)
        self.c.setFont(pdf_core.FONT_BOLD, 9.2)
        self.c.drawRightString(self.right - 9, y + h / 2 - 3.2, pdf_core.ar(title))
        if scale:
            self._scale_header(y, h)
        self.y = y

    def _scale_header(self, y, h):
        right = pdf_core.MARGIN_X + self.SCALE_WIDTH
        self.c.setStrokeColor(pdf_core.HEAD_BG)
        self.c.setLineWidth(0.5)
        self.c.line(right, y + 3, right, y + h - 3)
        for index in range(1, len(SCALE_OPTIONS)):
            x = pdf_core.MARGIN_X + index * self.SCALE_COL
            self.c.line(x, y + 3, x, y + h - 3)
        for index, option in enumerate(SCALE_OPTIONS):
            center_x = right - (index + 0.5) * self.SCALE_COL
            self.c.setFont(pdf_core.FONT_BOLD, 6.8)
            self.c.setFillColor(self.colors.white)
            self.c.drawCentredString(center_x, y + h - 9, pdf_core.ar(option))
            self.c.setFont(pdf_core.FONT_BOLD, 6.4)
            self.c.setFillColor(pdf_core.ACCENT)
            self.c.drawCentredString(center_x, y + 5.5, str(len(SCALE_OPTIONS) - index))

    def _scale_for(self, q):
        return _question_scale(q)

    def _inline_options(self, q):
        return _question_inline_options(q)

    def _opt_width(self, option):
        return 18 + self.c.stringWidth(pdf_core.ar(option), pdf_core.FONT_REGULAR, 8)

    def _option_rows(self, options, width):
        rows, current, used = [], [], 0.0
        for option in options:
            option_w = self._opt_width(option)
            if current and used + option_w > width:
                rows.append(current)
                current, used = [], 0.0
            current.append((option, option_w))
            used += option_w
        if current:
            rows.append(current)
        return rows or [[]]

    def _layout(self, q):
        scale = self._scale_for(q)
        if scale:
            text_w = self.right - 19 - (pdf_core.MARGIN_X + self.SCALE_WIDTH + 8)
            lines = _pdf_wrap(q.text, pdf_core.FONT_BOLD, 8.2, text_w, self.c)
            return {'scale': scale, 'lines': lines,
                    'height': max(24, len(lines) * 10.5 + 8)}
        if q.answer_type == 'Text':
            lines = _pdf_wrap(q.text, pdf_core.FONT_BOLD, 9, self.content_w - 22, self.c)
            return {'scale': (), 'lines': lines, 'height': 75 + len(lines) * 11}
        if q.answer_type == 'Number':
            lines = _pdf_wrap(q.text, pdf_core.FONT_BOLD, 8.6, self.content_w - 22, self.c)
            return {'scale': (), 'lines': lines, 'height': len(lines) * 11 + 28}
        options = self._inline_options(q)
        options_w = min(self.INLINE_WIDTH, self.content_w * 0.45)
        text_w = self.right - 19 - (pdf_core.MARGIN_X + options_w + 10)
        lines = _pdf_wrap(q.text, pdf_core.FONT_BOLD, 8.6, text_w, self.c)
        rows = self._option_rows(options, options_w)
        return {'scale': (), 'lines': lines, 'options': options, 'options_w': options_w,
                'height': max(len(lines) * 11 + 8, len(rows) * 13 + 8)}

    def _row_background(self, y, height):
        if self._row_parity % 2:
            self.c.setFillColor(pdf_core.STRIPE)
            self.c.rect(pdf_core.MARGIN_X, y, self.content_w, height, stroke=0, fill=1)
        self._row_parity += 1

    def _row_border(self, y):
        self.c.setStrokeColor(pdf_core.BORDER)
        self.c.setLineWidth(0.45)
        self.c.line(pdf_core.MARGIN_X, y, self.right, y)

    def _badge(self, number, center_y):
        if number is None:
            return
        self.c.setFillColor(pdf_core.DARK)
        self.c.circle(self.right - 9, center_y, 6.5, fill=1, stroke=0)
        self.c.setFillColor(self.colors.white)
        self.c.setFont(pdf_core.FONT_BOLD, 7)
        self.c.drawCentredString(self.right - 9, center_y - 2.4, str(number))

    def _question(self, q, layout):
        if layout['scale']:
            self._scale_question(q, layout)
        elif q.answer_type == 'Text':
            self._text_question(q, layout)
        elif q.answer_type == 'Number':
            self._number_question(q, layout)
        else:
            self._inline_question(q, layout)

    def _scale_question(self, q, layout):
        height = layout['height']
        top = self.y
        y = top - height
        center_y = y + height / 2
        self._row_background(y, height)
        self._row_border(y)
        self.c.setStrokeColor(pdf_core.BORDER)
        self.c.setLineWidth(0.4)
        for index in range(1, len(SCALE_OPTIONS)):
            x = pdf_core.MARGIN_X + index * self.SCALE_COL
            self.c.line(x, y, x, top)
        scale_right = pdf_core.MARGIN_X + self.SCALE_WIDTH
        self.c.line(scale_right, y, scale_right, top)
        self.c.setStrokeColor(pdf_core.DARK)
        self.c.setLineWidth(0.8)
        for index in range(len(SCALE_OPTIONS)):
            center_x = scale_right - (index + 0.5) * self.SCALE_COL
            self.c.rect(center_x - 3.2, center_y - 3.2, 6.4, 6.4, stroke=1, fill=0)
        self._badge(q.number, center_y)

        text_right = self.right - 19
        lines = layout['lines']
        first_baseline = center_y + (len(lines) - 1) * 5.25 - 2.9
        self.c.setFont(pdf_core.FONT_BOLD, 8.2)
        self.c.setFillColor(pdf_core.INK)
        for index, line in enumerate(lines):
            self.c.drawRightString(text_right, first_baseline - index * 10.5, pdf_core.ar(line))
        self.y = y

    def _inline_question(self, q, layout):
        height = layout['height']
        top = self.y
        y = top - height
        self._row_background(y, height)
        self._row_border(y)
        self._badge(q.number, y + height / 2)

        lines = layout['lines']
        first_baseline = y + (height + len(lines) * 11) / 2 - 8
        self.c.setFont(pdf_core.FONT_BOLD, 8.6)
        self.c.setFillColor(pdf_core.INK)
        for index, line in enumerate(lines):
            self.c.drawRightString(self.right - 19, first_baseline - index * 11,
                                   pdf_core.ar(line))

        rows = self._option_rows(layout['options'], layout['options_w'])
        options_right = pdf_core.MARGIN_X + layout['options_w']
        option_baseline = y + (height + len(rows) * 13) / 2 - 8.5
        self.c.setStrokeColor(pdf_core.DARK)
        self.c.setLineWidth(0.8)
        self.c.setFillColor(pdf_core.INK)
        self.c.setFont(pdf_core.FONT_REGULAR, 8)
        for row_index, row in enumerate(rows):
            x = options_right
            baseline = option_baseline - row_index * 13
            for option, option_w in row:
                box_x = x - 6
                self.c.rect(box_x, baseline - 1, 6, 6, stroke=1, fill=0)
                shown = _pdf_clip(option, pdf_core.FONT_REGULAR, 8,
                                  layout['options_w'] - 14, self.c)
                self.c.drawRightString(box_x - 4, baseline, pdf_core.ar(shown))
                x -= option_w
        self.y = y

    def _number_question(self, q, layout):
        height = layout['height']
        top = self.y
        y = top - height
        self._row_background(y, height)
        self._row_border(y)
        self._badge(q.number, y + height / 2)
        lines = layout['lines']
        self.c.setFont(pdf_core.FONT_BOLD, 8.6)
        self.c.setFillColor(pdf_core.INK)
        for index, line in enumerate(lines):
            self.c.drawRightString(self.right - 19, top - 11 - index * 11, pdf_core.ar(line))
        line_y = y + 9
        self.c.setStrokeColor(pdf_core.DARK)
        self.c.setLineWidth(0.8)
        self.c.line(pdf_core.MARGIN_X + 10, line_y, pdf_core.MARGIN_X + 100, line_y)
        self.c.setFont(pdf_core.FONT_REGULAR, 7.5)
        self.c.setFillColor(pdf_core.MUTED)
        low = str(q.min_value) if q.min_value is not None else '—'
        high = str(q.max_value) if q.max_value is not None else '—'
        rng = f'({low}\u2013{high})'
        self.c.drawString(pdf_core.MARGIN_X + 104, line_y - 1, rng)
        self.y = y

    def _text_question(self, q, layout):
        height = layout['height']
        top = self.y
        y = top - height
        self.c.setFillColor(pdf_core.STRIPE)
        self.c.setStrokeColor(pdf_core.BORDER)
        self.c.setLineWidth(0.6)
        self.c.roundRect(pdf_core.MARGIN_X, y, self.content_w, height, 3, fill=1, stroke=1)
        self.c.setFillColor(pdf_core.DARK)
        self.c.setFont(pdf_core.FONT_BOLD, 9)
        for index, line in enumerate(layout['lines']):
            self.c.drawRightString(self.right - 10, top - 14 - index * 11, pdf_core.ar(line))
        self.c.setStrokeColor(pdf_core.MUTED)
        self.c.setLineWidth(0.5)
        self.c.setDash([1, 2.5], 0)
        for index in range(3):
            line_y = top - 21 - len(layout['lines']) * 11 - index * 16
            self.c.line(pdf_core.MARGIN_X + 10, line_y, self.right - 10, line_y)
        self.c.setDash()
        self.y = y - 10
        self._row_parity = 0

    def _empty_note(self):
        self._fit(40)
        self.c.setFont(pdf_core.FONT_BOLD, 10)
        self.c.setFillColor(pdf_core.MUTED)
        self.c.drawCentredString(self.page_w / 2, self.y - 24,
                                 pdf_core.ar('لا توجد أسئلة معتمدة لهذا النموذج.'))
        self.y -= 40

    # ---------- الوثيقة ----------

    def _block(self, block):
        group = block['group']
        questions = block['questions']
        if not questions:
            return
        scale = any(self._scale_for(q) for q in questions)
        if scale and group is None:
            group = SimpleNamespace(title='أسئلة الاستبيان')
        layouts = {q.pk: self._layout(q) for q in questions}
        preview_h = sum(layouts[q.pk]['height'] for q in questions[:3])
        if group:
            preview_h += self.GROUP_HEIGHT
        if (self.y - preview_h < self.BOTTOM
                and self.y < self.page_h - self.TOP_FIRST - 1):
            self._page()
        if group:
            self._group_header(group, scale)
        for q in questions:
            layout = layouts[q.pk]
            if self.y - layout['height'] < self.BOTTOM:
                self._page()
                if group:
                    self._group_header(group, scale)
            self._question(q, layout)

    def build(self):
        question_groups = grouped_template_questions(self.link.template, self.forms[0].template_version or self.link.template_version)
        counter = 0
        has_questions = False
        for block in question_groups:
            for q in block['questions']:
                has_questions = True
                if q.answer_type == 'Text':
                    q.number = None
                else:
                    counter += 1
                    q.number = counter
        ranges = []
        for form in self.forms:
            self._page(first=True)
            self.form = form
            start_page = self.c.page_number
            self._header_band()
            self._meta_block()
            self._row_parity = 0
            if has_questions:
                for block in question_groups:
                    self._block(block)
            else:
                self._empty_note()
            ranges.append((start_page, self.c.page_number))
        self._label_pages(ranges)
        self._footer()
        self.c.showPage()
        self.c.save()
        return self.buffer.getvalue()

    def _label_pages(self, ranges):
        """يعيد ترقيم كل استمارة على حدة: نسخة من صفحتين تُرقّم 1 من 2 ثم 2 من 2."""
        for start, end in ranges:
            total = end - start + 1
            for page in range(start, end + 1):
                self.c.page_labels[page] = f'صفحة {page - start + 1} من {total}'


class EvaluationPaperPrintView(CapabilityRequiredMixin, TemplateView):
    """قائمة دفعات الاستمارات + توليد PDF مباشر لدفعة محددة."""

    any_capabilities = (Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT)
    template_name = 'training/evaluation_paper_print.html'

    def _get_link(self):
        link_id = self.request.GET.get('link')
        if not link_id:
            return None
        return get_object_or_404(paper_links(self.request.user), pk=link_id if link_id.isdigit() else 0)

    def get(self, request, *args, **kwargs):
        link = self._get_link()
        if link is None:
            return super().get(request, *args, **kwargs)
        run_no = request.GET.get('batch') or ''
        if run_no.isdigit():
            forms = list(
                paper_forms(request).filter(link=link, run_no=int(run_no))
                .select_related('group__hall__center', 'group__center')
                .prefetch_related('group__trainers__trainer'))
            if forms:
                writer = _EvalSheetWriter(link, forms)
                pdf_bytes = writer.build()
                response = HttpResponse(pdf_bytes, content_type='application/pdf')
                response['Content-Disposition'] = f'inline; filename="eval-forms-{link.pk}-{run_no}.pdf"'
                return response
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        link = self._get_link()
        batches = (paper_forms(self.request).filter(link=link).values('run_no')
                   .annotate(forms_count=Count('id'), printed_at=Max('printed_at'),
                             printed_by=Max('printed_by'), group_name=Max('group_name'),
                             delivery_type=Max('group__delivery_type'))
                   .order_by('-run_no')) if link else []
        context = super().get_context_data(**kwargs)
        group_param = self.request.GET.get('group', '')
        fixed_group = None
        if group_param and link:
            fixed_group = get_object_or_404(paper_groups(self.request.user),
                                            pk=group_param if group_param.isdecimal() else 0, event=link.event)
        context.update(
            link=link,
            links=paper_links(self.request.user) if link is None else [],
            selected_group=fixed_group.pk if fixed_group else None, fixed_group=fixed_group,
            batches=batches,
            print_groups=paper_groups(self.request.user).filter(event=link.event).exclude(status=Statuses.CANCELLED) if link else [],
            can_print_batch=bool(link and link.active and link.template.status == Statuses.APPROVED
                                 and (not fixed_group or fixed_group.status != Statuses.CANCELLED)),
            page_title='طباعة الاستمارات الورقية' if link is None else f'نسخ استمارات {link.template.name}',
            page_subtitle=('اختر حدثًا لعرض دفعات استماراته' if link is None
                           else f'{link.event.code} · {link.event.name}'),
            page_icon='print',
        )
        return context


class EvaluationPaperView(CapabilityRequiredMixin, TemplateView):
    """إدخال مستقل لكل باركود؛ لا تُجمع هوية المتدرب أو تربط بالرد الورقي."""

    any_capabilities = (Caps.TRAINING_OPERATIONS, Caps.TRAINING_ASSESSMENT)
    template_name = 'training/evaluation_paper.html'

    @staticmethod
    def _revision(response):
        values = list(response.answers.order_by('question_id').values_list(
            'question_id', 'number_value', 'option_value', 'text_value')) if response else []
        return hashlib.sha256(str(values).encode()).hexdigest()

    def _forms(self):
        return paper_forms(self.request).select_related(
            'link__template', 'link__template_version', 'link__event__program', 'group', 'template_version')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        code = (self.request.GET.get('scan') or self.request.POST.get('scan') or '').strip()
        paper = self._forms().filter(code=code).first() if code else None
        if code and paper is None:
            messages.error(self.request, 'الباركود غير موجود أو خارج نطاق صلاحيتك.')
        link_id = self.request.GET.get('link', '')
        link = paper.link if paper else (paper_links(self.request.user).filter(pk=int(link_id)).first()
                                       if link_id.isdigit() else None)
        batch = self.request.GET.get('batch', '')
        forms = self._forms().filter(link=link) if link else self._forms().none()
        if paper:
            batch = str(paper.run_no)
            forms = forms.filter(group_id=paper.group_id)
        if batch.isdigit():
            forms = forms.filter(run_no=int(batch))
        total = forms.count()
        done = forms.filter(status='Used').count()
        existing = paper.responses.order_by('pk').first() if paper else None
        correcting = bool(existing and (self.request.GET.get('correct') == '1' or self.request.POST.get('action') == 'correct'))
        groups = grouped_template_questions(link.template, paper.template_version or link.template_version) if paper else []
        # Add question numbering like printed version (skip Text type questions)
        counter = 0
        for block in groups:
            for question in block['questions']:
                if question.answer_type == 'Text':
                    question.number = None
                else:
                    counter += 1
                    question.number = counter
        values = {answer.question_id: (answer.number_value if answer.number_value is not None
                                      else answer.option_value or answer.text_value)
                  for answer in existing.answers.all()} if existing else {}
        for block in groups:
            for question in block['questions']:
                question.prefill = values.get(question.pk, '')
        next_form = forms.filter(status='Printed').exclude(pk=paper.pk if paper else None).order_by('pk').first()
        context.update(
            page_title='إدخال استبيانات التقييم', page_subtitle='امسح الباركود، أدخل الإجابات، ثم انتقل للاستمارة التالية',
            page_icon='star', links=paper_links(self.request.user), link=link, current_form=paper,
            question_groups=groups, existing=existing, done_count=done, rows_total=total,
            correcting=correcting, readonly=bool(existing and not correcting), revision=self._revision(existing),
            pending_total=total-done, progress=round(done*100/total) if total else 0,
            batch=batch, next_form=next_form,
            selected_group=paper.group_id if paper else (self.request.POST.get('group') or self.request.GET.get('group', '')),
            recent=forms.filter(status='Used').order_by('-id')[:5],
        )
        self._set_breadcrumbs(paper, link)
        return context

    def _set_breadcrumbs(self, paper, link):
        """مسار يعكس واجهة الدخول الفعلية: تنسيق مجموعة أو تبويب استبيانات الحدث."""
        request = self.request
        if request.user.has_any(Caps.TRAINING_OPERATIONS, Caps.TRAINING_COORDINATION):
            chain = [{'label': 'تنسيق التدريب', 'url': reverse('training:operations')}]
            group = paper.group if paper is not None else None
            if group is None:
                group_id = request.POST.get('group') or request.GET.get('group', '')
                if group_id.isdigit():
                    group = paper_groups(request.user).filter(pk=group_id).first()
            if group is not None:
                chain.append({'label': f'تنسيق {group.name}',
                              'url': reverse('training:group_workspace', args=[group.pk]) + '?tab=evaluations'})
            elif link is not None:
                chain.append({'label': link.event.code,
                              'url': f"{reverse('training:event_detail', args=[link.event_id])}?tab=evaluations"})
        else:
            chain = [{'label': 'استبيانات التقييم', 'url': reverse('training:evaluations')}]
        chain.append({'label': 'إدخال الاستمارات'})
        request.breadcrumb_chain = chain

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        code = (request.POST.get('scan') or '').strip()
        paper = self._forms().filter(code=code).first()
        if paper is None:
            messages.error(request, 'الباركود غير موجود أو خارج نطاق صلاحيتك.')
            params = {key: request.POST[key] for key in ('link', 'group') if request.POST.get(key, '').isdecimal()}
            return redirect(reverse('training:evaluation_paper', query=params))
        # Lock the serial itself so two coordinators cannot save it twice.
        EvaluationPaperForm.objects.select_for_update().get(pk=paper.pk)
        paper.refresh_from_db()
        link = paper.link
        existing = paper.responses.order_by('pk').first()
        correction = request.POST.get('action') == 'correct'
        reason = request.POST.get('reason', '').strip()
        if existing and correction:
            if not reason or request.POST.get('revision') != self._revision(existing):
                messages.error(request, 'اذكر سبب التصحيح؛ وإذا تغير الرد فأعد فتحه قبل التعديل.')
                return redirect(f"{reverse('training:evaluation_paper')}?scan={paper.code}&correct=1")
        elif existing or paper.status == 'Used':
            messages.warning(request, 'هذه الاستمارة مسجلة بالفعل؛ لم تُحفظ إجابة مكررة.')
            return redirect(f"{reverse('training:evaluation_paper')}?scan={paper.code}")
        try:
            answers = validated_answers(request.POST, link.template, paper.template_version or link.template_version)
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
            context = self.get_context_data()
            for block in context['question_groups']:
                for question in block['questions']:
                    question.prefill = request.POST.get(f'q_{question.pk}', '')
            return self.render_to_response(context)
        if existing:
            audit(actor=request.user, action='CorrectPaperEvaluation', module='training', entity='EvaluationResponse',
                  entity_id=existing.pk, details=f'{paper.code} · {reason[:400]} · القيم السابقة: '
                  + str(list(existing.answers.values('question_id', 'number_value', 'option_value', 'text_value'))), request=request)
            response = existing
            response.answers.all().delete()
        else:
            subject_file_number, subject_name = _response_subject(
                link.template, link.event, paper.group)
            response = EvaluationResponse.objects.create(
                template=link.template, event=link.event, group=paper.group, source='Paper',
                paper_form=paper, paper_form_no=paper.code, anonymous=True,
                audience='Trainee',
                subject_file_number=subject_file_number, subject_name=subject_name,
                responded_by=request.user.username,
                template_version=paper.template_version or link.template_version or pin_template_version(link.template, request.user))
        save_template_answers(request, link.template, response, answers)
        paper.status = 'Used'
        paper.save(update_fields=['status'])
        audit(actor=request.user, action='PaperEvaluation', module='training', entity='EvaluationResponse',
              entity_id=response.pk, details=f'{paper.code} · {link.event.code}', request=request)
        messages.success(request, f'تم حفظ الاستمارة {paper.code} بنجاح. جاهز للاستمارة التالية.')
        # Return to the scanner, never assume that paper order matches serial order.
        group_query = f'&group={paper.group_id}' if paper.group_id else ''
        return redirect(f"{reverse('training:evaluation_paper')}?link={link.pk}&batch={paper.run_no}{group_query}")
