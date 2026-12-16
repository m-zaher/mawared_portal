"""أوامر الإسناد الصادرة للجهات الخارجية.

كل أمر إسناد يربط جهة خارجية بعدة برامج، ولكل برنامج عدد متعاقد عليه
وعدد مجموعات. تُحسب الاستخدامات الفعلية (السعة والمجموعات) من مجموعات
التنفيذ المرتبطة بالأمر لمقارنة المتعاقد عليه بالمستخدم ومنع التجاوز.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import models, transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.services import audit
from core.table import Column, TableMixin

from ..forms import upload_error
from ..models import Contract, ContractProgram, EventGroup, ExternalEntity, Statuses, TrainingProgram

CONTRACT_STATUS_CHOICES = [
    (Statuses.DRAFT, 'مسودة'), (Statuses.ACTIVE, 'ساري'), (Statuses.EXPIRED, 'منتهي'),
    (Statuses.SUSPENDED, 'موقوف'), (Statuses.CANCELLED, 'ملغى'),
]


def _usage_map():
    """استخدام أوامر الإسناد: (سعة، عدد مجموعات) لكل زوج (أمر إسناد، برنامج)."""
    rows = (EventGroup.objects
            .filter(contract__isnull=False)
            .exclude(status=Statuses.CANCELLED)
            .exclude(event__status=Statuses.CANCELLED)
            .values_list('contract_id', 'event__program_id')
            .annotate(capacity=Sum('capacity'), groups=Count('id')))
    return {(cid, pid): (capacity or 0, count) for cid, pid, capacity, count in rows}


def _metrics(contract, usage):
    lines = contract.contract_programs.all()
    contracted = groups = used_capacity = used_groups = 0
    for line in lines:
        contracted += line.contracted_count
        groups += line.groups_count
        capacity, count = usage.get((contract.pk, line.program_id), (0, 0))
        used_capacity += capacity
        used_groups += count
    return {
        'contracted': contracted, 'groups': groups,
        'used_capacity': used_capacity, 'used_groups': used_groups,
        'remaining_capacity': max(0, contracted - used_capacity),
        'remaining_groups': max(0, groups - used_groups),
    }


def _next_serial_no():
    prefix = f'AO-{timezone.now().year}-'
    numbers = [row.serial_no for row in
               Contract.objects.filter(serial_no__startswith=prefix).only('serial_no')]
    highest = 0
    for value in numbers:
        try:
            highest = max(highest, int(value[len(prefix):]))
        except (TypeError, ValueError):
            continue
    return f'{prefix}{highest + 1:04d}'


def _parse_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


class ContractOrdersView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/assignment_orders.html'
    context_object_name = 'objects'
    table_default_size = 25
    table_max_export = 5000
    table_search_fields = ['contract_no', 'serial_no', 'external_entity__name']
    table_export_name = 'أوامر-الإسناد'
    table_export_title = 'أوامر الإسناد'
    table_audit_entity = 'Contract'

    def _usage(self):
        if not hasattr(self, '_usage_cache'):
            self._usage_cache = _usage_map()
        return self._usage_cache

    def _metrics(self, contract):
        return _metrics(contract, self._usage())

    def _entity_id(self):
        try:
            return int(self.request.GET.get('entity', '') or self.request.POST.get('entity', ''))
        except (TypeError, ValueError):
            return None

    def _entity(self):
        entity_id = self._entity_id()
        return ExternalEntity.objects.filter(pk=entity_id).first() if entity_id else None

    def _list_url(self, entity_id=None):
        url = reverse('training:assignment_orders')
        if entity_id:
            url += f'?entity={entity_id}'
        return url

    @property
    def table_columns(self):
        entity_options = [{'value': str(row.pk), 'label': row.name}
                          for row in ExternalEntity.objects.order_by('name')]
        return [
            Column('serial_no', 'الرقم التسلسلي', filter='none', sort_field='serial_no'),
            Column('contract_no', 'رقم أمر الإسناد', sort_field='contract_no'),
            Column('assignment_date', 'تاريخ الأمر', filter='none', align='end',
                   sort_field='assignment_date'),
            Column('external_entity', 'الجهة الخارجية', filter='select',
                   filter_field='external_entity_id', cast='int',
                   sort_field='external_entity__name', options=entity_options,
                   export=lambda o: o.external_entity.name),
            Column('programs', 'البرامج المشمولة', filter='none',
                   export=lambda o: '، '.join(
                       line.program.name for line in o.contract_programs.all())),
            Column('contracted', 'المتعاقد عليه', filter='none', align='end',
                   export=lambda o: self._metrics(o)['contracted'],
                   sub=lambda o: f"متبقي {self._metrics(o)['remaining_capacity']:,}"),
            Column('groups', 'المجموعات', filter='none', align='end',
                   export=lambda o: self._metrics(o)['groups'],
                   sub=lambda o: f"متبقي {self._metrics(o)['remaining_groups']:,}"),
            Column('period', 'فترة السريان', filter='none',
                   export=lambda o: ' — '.join(filter(None, [
                       o.start_date.strftime('%d/%m/%Y') if o.start_date else '',
                       o.end_date.strftime('%d/%m/%Y') if o.end_date else '']))),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   options=[{'value': value, 'label': label} for value, label in CONTRACT_STATUS_CHOICES],
                   export=lambda o: o.get_status_display()),
            Column('actions', '', filter='none', exportable=False),
        ]

    def get_base_queryset(self):
        queryset = (Contract.objects
                    .select_related('external_entity')
                    .prefetch_related('contract_programs__program')
                    .order_by('-assignment_date', 'contract_no'))
        entity_id = self._entity_id()
        if entity_id:
            queryset = queryset.filter(external_entity_id=entity_id)
        return queryset

    def get_row_actions(self, obj):
        if not self.request.user.has_cap(Caps.TRAINING_MASTERS):
            return []
        entity_id = self._entity_id()
        query = f'?entity={entity_id}' if entity_id else ''
        return [
            {'label': 'تعديل', 'icon': 'edit', 'tone': '',
             'url': f'{reverse("training:assignment_orders")}?edit={obj.pk}{query}'},
            {'label': 'حذف', 'icon': 'trash', 'tone': 'danger',
             'url': f'{reverse("training:assignment_orders")}?delete={obj.pk}{query}'},
        ]

    def _order_form(self, contract=None, posted=None):
        """حالة نموذج أمر الإسناد: قيم الحقول + صفوف البرامج (من العقد أو من البيانات المُرسلة)."""
        values = {
            'contract_no': '', 'assignment_date': '',
            'start_date': '', 'end_date': '', 'value': '', 'ceiling': '',
            'status': Statuses.ACTIVE, 'external_entity': '', 'attachment_name': '',
        }
        rows = [{'program_id': '', 'program_name': '', 'contracted_count': '',
                 'groups_count': '', 'used_capacity': 0, 'used_groups': 0}]
        if posted is not None:
            values.update({
                'contract_no': posted.get('contract_no', ''),
                'assignment_date': posted.get('assignment_date', ''),
                'start_date': posted.get('start_date', ''),
                'end_date': posted.get('end_date', ''),
                'value': posted.get('value', ''),
                'ceiling': posted.get('ceiling', ''),
                'status': posted.get('status', Statuses.ACTIVE),
                'external_entity': posted.get('external_entity', ''),
            })
            program_ids = posted.getlist('program_id')
            counts = posted.getlist('contracted_count')
            groups = posted.getlist('groups_count')
            programs = {p.pk: p for p in TrainingProgram.objects.filter(
                pk__in=[pid for pid in (_parse_int(v) for v in program_ids) if pid])}
            rows = []
            for index, raw_id in enumerate(program_ids):
                program = programs.get(_parse_int(raw_id))
                if program is None:
                    continue
                rows.append({
                    'program_id': str(program.pk), 'program_name': program.name,
                    'contracted_count': counts[index] if index < len(counts) else '',
                    'groups_count': groups[index] if index < len(groups) else '',
                    'used_capacity': 0, 'used_groups': 0,
                })
        elif contract is not None:
            values.update({
                'contract_no': contract.contract_no,
                'assignment_date': contract.assignment_date.strftime('%Y-%m-%d') if contract.assignment_date else '',
                'start_date': contract.start_date.strftime('%Y-%m-%d') if contract.start_date else '',
                'end_date': contract.end_date.strftime('%Y-%m-%d') if contract.end_date else '',
                'value': contract.value if contract.value is not None else '',
                'ceiling': contract.ceiling if contract.ceiling is not None else '',
                'status': contract.status,
                'external_entity': str(contract.external_entity_id),
                'attachment_name': contract.attachment.name.rsplit('/', 1)[-1] if contract.attachment else '',
            })
            usage = self._usage()
            rows = [{
                'program_id': str(line.program_id), 'program_name': line.program.name,
                'contracted_count': line.contracted_count, 'groups_count': line.groups_count,
                'used_capacity': usage.get((contract.pk, line.program_id), (0, 0))[0],
                'used_groups': usage.get((contract.pk, line.program_id), (0, 0))[1],
            } for line in contract.contract_programs.select_related('program').all()]
        return values, rows

    def _order_context(self, contract=None, *, posted=None, errors=None):
        entity = self._entity()
        values, rows = self._order_form(contract, posted)
        return {
            'order_open': True,
            'order_instance': contract,
            'order_values': values,
            'order_rows': rows,
            'order_errors': errors or [],
            'order_entity': entity,
            'order_entities': [] if entity else list(
                ExternalEntity.objects.order_by('name').only('pk', 'name')),
            'order_programs': list(TrainingProgram.objects.order_by('name').only('pk', 'name')),
            'order_status_choices': CONTRACT_STATUS_CHOICES,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        entity = self._entity()
        context.update(
            page_title='أوامر الإسناد',
            page_subtitle='إدارة أوامر الإسناد الصادرة للجهات الخارجية والبرامج المتعاقد عليها وأعداد المجموعات',
            page_icon='file',
            can_write=self.request.user.has_cap(Caps.TRAINING_MASTERS),
            entity=entity,
            entity_name=entity.name if entity else '',
            list_url=self._list_url(entity.pk if entity else None),
            table_extra_params={'entity': entity.pk} if entity else {},
        )
        if getattr(self, '_order_modal', None) is not None:
            context.update(self._order_modal)
        else:
            edit_id = self.request.GET.get('edit', '').strip()
            if self.request.GET.get('new'):
                context.update(self._order_context())
            elif edit_id:
                contract = get_object_or_404(
                    Contract.objects.prefetch_related('contract_programs__program'),
                    pk=_parse_int(edit_id) or 0)
                if entity and contract.external_entity_id != entity.pk:
                    raise PermissionDenied('أمر الإسناد لا يتبع هذه الجهة.')
                context.update(self._order_context(contract))
        return context

    def get(self, request, *args, **kwargs):
        delete_id = request.GET.get('delete', '').strip()
        if delete_id or request.GET.get('new') or request.GET.get('edit'):
            if not request.user.has_cap(Caps.TRAINING_MASTERS):
                raise PermissionDenied('لا تملك صلاحية إدارة أوامر الإسناد.')
        if delete_id:
            contract = get_object_or_404(Contract, pk=_parse_int(delete_id) or 0)
            entity = self._entity()
            if entity and contract.external_entity_id != entity.pk:
                raise PermissionDenied('أمر الإسناد لا يتبع هذه الجهة.')
            return render(request, 'training/confirm_action.html', {
                'page_title': 'حذف أمر إسناد',
                'page_subtitle': str(contract),
                'page_icon': 'trash',
                'message': 'سيتم حذف أمر الإسناد نهائيًا مع برامجه المتعاقد عليها. لا يمكن الحذف إذا كانت هناك مجموعات تدريبية مرتبطة به.',
                'back_url': self._list_url(entity.pk if entity else None),
                'list_url': self._list_url(entity.pk if entity else None),
                'button_label': 'حذف أمر الإسناد',
                'button_class': 'btn-danger',
            })
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        delete_id = request.GET.get('delete', '').strip()
        if delete_id:
            return self._delete(request, _parse_int(delete_id) or 0)
        return self._save(request)

    def _delete(self, request, contract_id):
        if not request.user.has_cap(self.resource_write_capability()):
            raise PermissionDenied('لا تملك صلاحية إدارة أوامر الإسناد.')
        contract = get_object_or_404(Contract, pk=contract_id)
        entity_id = contract.external_entity_id
        label = f'{contract.contract_no} — {contract.external_entity.name}'
        try:
            with transaction.atomic():
                contract.contract_programs.all().delete()
                contract.delete()
        except models.ProtectedError:
            messages.error(request, 'لا يمكن حذف أمر الإسناد لوجود مجموعات تدريبية مرتبطة به.')
            return redirect(self._list_url(entity_id))
        audit(actor=request.user, action='Delete', module='training', entity='Contract',
              entity_id=contract_id, details=label, request=request, severity='warning')
        messages.success(request, 'تم حذف أمر الإسناد.')
        return redirect(self._list_url(entity_id))

    def resource_write_capability(self):
        return Caps.TRAINING_MASTERS

    def _save(self, request):
        if not request.user.has_cap(self.resource_write_capability()):
            raise PermissionDenied('لا تملك صلاحية إدارة أوامر الإسناد.')
        posted = request.POST
        entity_scope = self._entity()
        entity_id = _parse_int(posted.get('external_entity', ''))
        if entity_scope:
            entity_id = entity_scope.pk
        entity = ExternalEntity.objects.filter(pk=entity_id).first() if entity_id else None

        errors = []
        contract_no = (posted.get('contract_no') or '').strip()
        assignment_date = parse_date(posted.get('assignment_date', '') or '')
        status = posted.get('status') or Statuses.ACTIVE
        start_date = parse_date(posted.get('start_date', '') or '')
        end_date = parse_date(posted.get('end_date', '') or '')

        if entity is None:
            errors.append('الجهة الخارجية مطلوبة.')
        if not contract_no:
            errors.append('رقم أمر الإسناد مطلوب.')
        if assignment_date is None:
            errors.append('تاريخ أمر الإسناد مطلوب.')
        if start_date and end_date and end_date < start_date:
            errors.append('تاريخ نهاية السريان يجب ألا يسبق تاريخ البداية.')
        if status not in {value for value, _label in CONTRACT_STATUS_CHOICES}:
            errors.append('حالة أمر الإسناد غير معروفة.')

        value = ceiling = None
        for name, label in (('value', 'القيمة'), ('ceiling', 'السقف المالي')):
            raw = (posted.get(name) or '').strip()
            if raw:
                try:
                    number = float(raw)
                except ValueError:
                    errors.append(f'{label} يجب أن تكون رقمًا.')
                    continue
                if name == 'value':
                    value = number
                else:
                    ceiling = number

        program_ids = posted.getlist('program_id')
        counts = posted.getlist('contracted_count')
        groups_counts = posted.getlist('groups_count')
        if not any((pid or '').strip() for pid in program_ids):
            errors.append('أضف برنامجًا واحدًا على الأقل لأمر الإسناد.')

        parsed_rows = []
        seen_programs = set()
        programs = {p.pk: p for p in TrainingProgram.objects.filter(
            pk__in=[pid for pid in (_parse_int(v) for v in program_ids) if pid])}
        for index, raw_id in enumerate(program_ids):
            program_id = _parse_int(raw_id)
            program = programs.get(program_id)
            contracted = _parse_int(counts[index]) if index < len(counts) else None
            groups_count = _parse_int(groups_counts[index]) if index < len(groups_counts) else None
            if not program:
                errors.append('اختر البرنامج لكل سطر.')
                continue
            if program_id in seen_programs:
                errors.append(f'لا يمكن تكرار البرنامج «{program.name}» في أمر الإسناد.')
                continue
            seen_programs.add(program_id)
            if contracted is None or contracted <= 0:
                errors.append(f'العدد المتعاقد عليه مطلوب لكل برنامج ({program.name}).')
            if groups_count is None or groups_count < 0:
                errors.append(f'عدد المجموعات لا يمكن أن يكون سالبًا ({program.name}).')
            parsed_rows.append({'program': program, 'contracted': contracted or 0,
                                'groups': groups_count or 0})

        contract_id = _parse_int(posted.get('contract_id', ''))
        contract = None
        if contract_id:
            contract = Contract.objects.filter(pk=contract_id).first()
            if contract is None:
                errors.append('أمر الإسناد غير موجود.')
            elif entity_scope and contract.external_entity_id != entity_scope.pk:
                errors.append('أمر الإسناد لا يتبع هذه الجهة.')

        duplicates = Contract.objects.filter(external_entity=entity, contract_no=contract_no)
        if contract:
            duplicates = duplicates.exclude(pk=contract.pk)
        if entity and duplicates.exists():
            errors.append('رقم أمر الإسناد مستخدم بالفعل لهذه الجهة.')

        usage = self._usage()
        if contract and not errors:
            submitted = {row['program'].pk for row in parsed_rows}
            existing = {line.program_id: line for line in contract.contract_programs.all()}
            for program_id, line in existing.items():
                capacity, count = usage.get((contract.pk, program_id), (0, 0))
                if capacity or count:
                    if program_id not in submitted:
                        errors.append(
                            f'لا يمكن حذف البرنامج «{line.program.name}» لارتباطه بمجموعات تدريبية.')
                    else:
                        row = next(r for r in parsed_rows if r['program'].pk == program_id)
                        if row['contracted'] < capacity:
                            errors.append(
                                f'لا يمكن تقليل «{line.program.name}» عن المستخدم فعليًا ({capacity}).')
                        if row['groups'] < count:
                            errors.append(
                                f'لا يمكن تقليل مجموعات «{line.program.name}» عن المستخدم فعليًا ({count}).')

        if errors:
            self._order_modal = self._order_context(
                contract, posted=posted, errors=errors)
            self.object_list = self.get_queryset()
            return render(request, self.template_name,
                          self.get_context_data(object_list=self.object_list), status=400)

        with transaction.atomic():
            if contract is None:
                contract = Contract(external_entity=entity, created_by=request.user,
                                    serial_no=_next_serial_no())
            contract.contract_no = contract_no
            contract.assignment_date = assignment_date
            contract.start_date = start_date
            contract.end_date = end_date
            contract.value = value
            contract.ceiling = ceiling
            contract.status = status
            contract.capacity = sum(row['contracted'] for row in parsed_rows)
            contract.covered_programs = '، '.join(
                row['program'].name for row in sorted(parsed_rows, key=lambda r: r['program'].name))
            if request.FILES.get('attachment'):
                file_error = upload_error(request.FILES['attachment'])
                if file_error:
                    messages.error(request, file_error)
                    return redirect(self._list_url(entity.pk))
                contract.attachment = request.FILES['attachment']
            contract.save()
            contract.contract_programs.all().delete()
            ContractProgram.objects.bulk_create([
                ContractProgram(contract=contract, program=row['program'],
                                contracted_count=row['contracted'], groups_count=row['groups'])
                for row in parsed_rows
            ])
        audit(actor=request.user, action='Save' if contract_id else 'Create', module='training',
              entity='Contract', entity_id=contract.pk,
              details=f'{contract.contract_no} — {entity.name}', request=request,
              new_values={'contract_no': contract_no, 'programs': len(parsed_rows)})
        messages.success(request, f'تم حفظ أمر الإسناد {contract.contract_no}.')
        return redirect(self._list_url(entity.pk))
