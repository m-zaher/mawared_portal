from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.models import User
from accounts.permissions import Caps, CapabilityRequiredMixin
from core.pdf import pdf_datetime
from core.services import audit, complete_notifications, notify, safe_redirect_target
from core.table import Column, TableMixin

from .models import Task


def _choice_options(choices):
    return [{'value': value, 'label': label} for value, label in choices]


def _task_columns(queue=False):
    columns = [
        Column('title', 'المهمة', sort_field='title'),
        Column('requester', 'مقدّم الطلب', filter_field=['requester__full_name', 'requester__username'],
               sort_field='requester__full_name', export=lambda t: t.requester.display_name if t.requester else ''),
    ]
    if queue:
        columns.append(Column('role', 'الدور المسؤول', filter='select', filter_field='assignee_role',
                              sort_field='assignee_role', export=lambda t: t.assignee_role))
    columns += [
        Column('priority', 'الأولوية', filter='select', sort_field='priority',
               options=_choice_options(Task.PRIORITY_CHOICES), export=lambda t: t.priority_label),
        Column('due_at', 'الاستحقاق', filter='none', align='end', sort_field='due_at',
               export=lambda t: pdf_datetime(t.due_at)),
        Column('status', 'الحالة', filter='select', sort_field='status',
               options=_choice_options(Task.STATUS_CHOICES), export=lambda t: t.status_label),
        Column('actions', '', filter='none', exportable=False),
    ]
    return columns


class MyTasksView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TASK_VIEW
    template_name = 'workflow/tasks.html'
    context_object_name = 'tasks'
    table_export_name = 'مهامي'
    table_export_title = 'مهامي'
    table_audit_entity = 'Task'
    table_search_fields = ['title', 'description', 'requester__full_name']
    table_columns = _task_columns(False)

    def get_base_queryset(self):
        queryset = Task.objects.for_user(self.request.user).select_related('requester', 'assignee')
        task_id = self.request.GET.get('task', '')
        if task_id:
            queryset = queryset.filter(pk=int(task_id)) if task_id.isascii() and task_id.isdigit() and len(task_id) < 12 else queryset.none()
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='مهامي', page_subtitle='مهام دورات العمل المسندة إليك', queue_mode=False,
                       can_manage=self.request.user.has_cap(Caps.TASK_MANAGE))
        return context


class TaskQueueView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TASK_MANAGE
    template_name = 'workflow/tasks.html'
    context_object_name = 'tasks'
    table_export_name = 'طابور-المهام'
    table_export_title = 'طابور المهام'
    table_audit_entity = 'Task'
    table_search_fields = ['title', 'description', 'requester__full_name']
    table_columns = _task_columns(True)

    def get_base_queryset(self):
        return Task.objects.open().in_scope(self.request.user).select_related('requester', 'assignee')

    def get_column_options(self, column):
        if column.key == 'role':
            base = Task.objects.open().in_scope(self.request.user)
            roles = base.exclude(assignee_role='').values_list('assignee_role', flat=True).distinct().order_by('assignee_role')
            return [{'value': role, 'label': role} for role in roles]
        return column.options

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='طابور المهام', page_subtitle='مهام دورات العمل المفتوحة داخل نطاقك', queue_mode=True,
                       can_manage=self.request.user.has_cap(Caps.TASK_MANAGE),
                       assignees=User.objects.filter(is_active=True).order_by('first_name', 'username')[:300])
        return context


class ClaimTaskView(CapabilityRequiredMixin, View):
    capability = Caps.TASK_VIEW

    def post(self, request, pk):
        task = get_object_or_404(Task.objects.open(), pk=pk)
        if task.assignee_id:
            messages.info(request, 'المهمة مسندة بالفعل.')
            return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:queue'))
        allowed = (task.assignee_role and task.assignee_role in request.user.role_codes) or (
            request.user.has_cap(Caps.TASK_MANAGE) and Task.objects.in_scope(request.user).filter(pk=task.pk).exists())
        if not allowed:
            raise PermissionDenied('هذه المهمة ليست مفتوحة لدورك.')
        task.assignee = request.user
        task.status = Task.IN_PROGRESS
        task.save(update_fields=['assignee', 'status', 'updated_at'])
        complete_notifications('Task', task.pk)
        audit(actor=request.user, action='TaskClaimed', entity='Task', entity_id=task.pk, request=request)
        notify(request.user, 'تم استلام المهمة', task.title, '', category='Info', module='workflow')
        messages.success(request, 'تم استلام المهمة.')
        return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:my_tasks'))


class ReleaseTaskView(CapabilityRequiredMixin, View):
    capability = Caps.TASK_VIEW

    def post(self, request, pk):
        task = get_object_or_404(Task.objects.open(), pk=pk)
        if task.assignee_id != request.user.id and not request.user.has_cap(Caps.TASK_MANAGE):
            raise PermissionDenied('هذه المهمة ليست مسندة إليك.')
        if task.assignee_id != request.user.id and not Task.objects.in_scope(request.user).filter(pk=task.pk).exists():
            raise PermissionDenied('هذه المهمة خارج نطاق وحدتك التنظيمية.')
        task.assignee = None
        task.status = Task.OPEN
        task.save(update_fields=['assignee', 'status', 'updated_at'])
        complete_notifications('Task', task.pk)
        audit(actor=request.user, action='TaskReleased', entity='Task', entity_id=task.pk, request=request)
        messages.success(request, 'تم تحرير المهمة وإعادتها للطابور.')
        return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:queue'))


class ReassignTaskView(CapabilityRequiredMixin, View):
    capability = Caps.TASK_MANAGE

    def post(self, request, pk):
        task = get_object_or_404(Task.objects.in_scope(request.user), pk=pk)
        if not task.is_open:
            messages.info(request, 'المهمة مغلقة بالفعل.')
            return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:queue'))
        target = get_object_or_404(User, pk=request.POST.get('assignee'), is_active=True)
        task.assignee = target
        task.status = Task.IN_PROGRESS
        task.save(update_fields=['assignee', 'status', 'updated_at'])
        complete_notifications('Task', task.pk)
        audit(actor=request.user, action='TaskReassigned', entity='Task', entity_id=task.pk,
              details=f'{task.title} → {target.display_name}', request=request)
        if target.id != request.user.id:
            notify(target, 'تم إسناد مهمة إليك', task.title,
                   reverse('workflow:my_tasks') + f'?task={task.pk}', category='Action', module='workflow',
                   subject_type='Task', subject_id=task.pk,
                   required_action='مراجعة المهمة وتنفيذها')
        messages.success(request, f'تم إسناد المهمة إلى {target.display_name}.')
        return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:queue'))


class CompleteTaskView(CapabilityRequiredMixin, View):
    capability = Caps.TASK_VIEW

    def post(self, request, pk):
        task = get_object_or_404(Task, pk=pk)
        assigned = task.assignee_id == request.user.id or (
            task.assignee_id is None and task.assignee_role in request.user.role_codes
        )
        if not assigned:
            if not request.user.has_cap(Caps.TASK_MANAGE):
                raise PermissionDenied('هذه المهمة ليست مسندة إليك.')
            if not Task.objects.in_scope(request.user).filter(pk=task.pk).exists():
                raise PermissionDenied('هذه المهمة خارج نطاق وحدتك التنظيمية.')
        if not task.is_open:
            messages.info(request, 'المهمة مغلقة بالفعل.')
            return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:my_tasks'))

        task.status = Task.DONE
        task.completed_at = timezone.now()
        task.save(update_fields=['status', 'completed_at', 'updated_at'])
        complete_notifications('Task', task.pk)
        audit(actor=request.user, action='TaskDone', entity='Task', entity_id=task.pk, request=request)
        if task.requester_id and task.requester_id != request.user.id:
            notify(task.requester, 'تم إنجاز مهمة', f'تم إنجاز المهمة: {task.title}', '', 'task')
        messages.success(request, 'تم إنجاز المهمة.')
        return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:my_tasks'))


class CancelTaskView(CapabilityRequiredMixin, View):
    capability = Caps.TASK_MANAGE

    def post(self, request, pk):
        task = get_object_or_404(Task.objects.in_scope(request.user), pk=pk)
        if not task.is_open:
            messages.info(request, 'المهمة مغلقة بالفعل.')
        else:
            task.status = Task.CANCELLED
            task.completed_at = timezone.now()
            task.save(update_fields=['status', 'completed_at', 'updated_at'])
            complete_notifications('Task', task.pk)
            audit(actor=request.user, action='TaskCancelled', entity='Task', entity_id=task.pk, request=request)
            messages.success(request, 'تم إلغاء المهمة.')
        return redirect(safe_redirect_target(request, request.POST.get('next'), 'workflow:queue'))
