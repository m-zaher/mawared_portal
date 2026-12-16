from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from accounts.models import User
from accounts.permissions import Caps, CapabilityRequiredMixin

from .catalog import (
    EXTRA_SERVICE_CARDS, PORTAL_APPS, SERVICES,
    category_label, service_status_label,
)
from .delivery import MAX_ATTEMPTS, deliver, deliver_pending
from .models import (
    Announcement, AuditLog, City, Governorate, Notification, NotificationTemplate,
    ReferenceItem, SystemSetting,
)
from .pdf import pdf_datetime
from .services import audit, safe_redirect_target
from .table import Column, TableMixin


class ProtectedMediaView(LoginRequiredMixin, View):
    """تقديم ملفات MEDIA للمستخدمين المسجلين فقط — بديل آمن عن static()
    في بيئة الإنتاج حيث لا تعمل خدمة الملفات الثابتة افتراضيًا."""

    def get(self, request, path):
        root = Path(settings.MEDIA_ROOT).resolve()
        target = (root / path).resolve()
        if root not in target.parents or not target.is_file():
            raise Http404
        return FileResponse(target.open('rb'))


class HomeView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'core/dashboard.html'

    def get_context_data(self, **kwargs):
        from selfservice.models import ServiceRequest
        from training.models import Certificate, Nomination, TrainingEvent, TrainingResult
        from workflow.models import Task

        user = self.request.user
        my_requests = ServiceRequest.objects.filter(requester=user)
        my_tasks = Task.objects.for_user(user) if user.has_cap(Caps.TASK_VIEW) else Task.objects.none()
        counts = {row['status']: row['n'] for row in my_requests.values('status').annotate(n=Count('id'))}
        context = super().get_context_data(**kwargs)

        training_stats = None
        my_nominations = Nomination.objects.none()
        my_results = TrainingResult.objects.none()
        if user.has_cap(Caps.TRAINING_VIEW) and user.employee_file_number:
            my_nominations = Nomination.objects.filter(
                employee_file_number=user.employee_file_number,
            ).select_related('event', 'event__program', 'group').order_by('-created_at')[:5]
            my_results = TrainingResult.objects.filter(
                employee_file_number=user.employee_file_number,
            ).select_related('event', 'event__program').order_by('-created_at')[:5]
            training_stats = {
                'upcoming': Nomination.objects.filter(
                    employee_file_number=user.employee_file_number,
                    status='Confirmed',
                    event__start_date__gte=timezone.localdate(),
                ).count(),
                'certificates': Certificate.objects.filter(
                    employee_file_number=user.employee_file_number, revoked=False,
                ).count(),
                'passed': TrainingResult.objects.filter(
                    employee_file_number=user.employee_file_number, status='Passed', approved=True,
                ).count(),
            }

        favorites = self._favorites()
        services = [dict(item) for item in SERVICES]
        for item in services:
            item['url'] = self._safe_url(item.get('url_name'))
            item['category_label'] = category_label(item['category'])
            item['status_label'] = service_status_label(item['status'])
        quick = [item for item in services if item['code'] in favorites][:4] or services[:4]
        extra = [dict(item, url=self._safe_url(item.get('url_name'))) for item in EXTRA_SERVICE_CARDS]

        context.update(
            page_title='الرئيسية',
            page_subtitle='خدماتك وطلباتك ومهامك وإشعاراتك في مكان واحد',
            page_icon='home',
            welcome_name=user.display_name.split()[0] if user.display_name else user.username,
            role_label=user.primary_role.name if user.primary_role else 'مستخدم',
            stats={
                'requests_total': sum(counts.values()),
                'requests_open': counts.get(ServiceRequest.SUBMITTED, 0),
                'requests_returned': counts.get(ServiceRequest.RETURNED, 0),
                'requests_approved': counts.get(ServiceRequest.APPROVED, 0),
                'requests_rejected': counts.get(ServiceRequest.REJECTED, 0),
                'requests_drafts': counts.get(ServiceRequest.DRAFT, 0),
                'tasks_open': my_tasks.count(),
                'tasks_overdue': my_tasks.filter(due_at__lt=timezone.now()).count(),
                'unread': Notification.objects.inbox(user).filter(read_at__isnull=True).count(),
                'pending': ServiceRequest.objects.pending_for(user).count() if user.has_cap(Caps.REQUEST_MANAGE) else 0,
            },
            recent_requests=my_requests.select_related('request_type').order_by('-created_at')[:5],
            recent_tasks=my_tasks.select_related('requester')[:5],
            recent_notifications=Notification.objects.inbox(user).recent()[:5],
            quick_services=quick,
            extra_services=extra,
            open_announcements=Announcement.objects.filter(status='open', is_active=True).order_by('to_date')[:4],
            my_nominations=my_nominations,
            my_results=my_results,
            training_stats=training_stats,
            training_events=TrainingEvent.objects.filter(
                status__in=['OpenNomination', 'Approved', 'InProgress'],
            ).select_related('program').order_by('start_date')[:4] if user.has_cap(Caps.TRAINING_VIEW) else [],
            apps=PORTAL_APPS,
            can_submit=user.has_cap(Caps.REQUEST_SUBMIT),
            can_manage=user.has_cap(Caps.REQUEST_MANAGE),
            can_view_tasks=user.has_cap(Caps.TASK_VIEW),
            can_training=user.has_cap(Caps.TRAINING_VIEW),
            can_admin=user.has_cap(Caps.ADMIN),
        )
        return context

    def _favorites(self):
        raw = self.request.COOKIES.get('mp_fav_services', '')
        codes = [value for value in raw.split('|') if value]
        if not codes:
            return ['LEAVE_REQUEST', 'LOAN_REQUEST', 'JOB_APPLICATION', 'HEALTH_CLINIC_BOOKING']
        return codes[:8]

    @staticmethod
    def _safe_url(name):
        if not name:
            return ''
        try:
            return reverse(name)
        except NoReverseMatch:
            return ''


class ServiceDirectoryView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'selfservice/services.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        favorites = [value for value in self.request.COOKIES.get('mp_fav_services', '').split('|') if value]
        services = [dict(item) for item in SERVICES]
        for item in services:
            try:
                item['url'] = reverse(item['url_name']) if item.get('url_name') else ''
            except NoReverseMatch:
                item['url'] = ''
            item['category_label'] = category_label(item['category'])
            item['status_label'] = service_status_label(item['status'])
            item['favorite'] = item['code'] in favorites
        context.update(
            page_title='دليل الخدمات',
            page_subtitle='كل الخدمات الإلكترونية المتاحة لك',
            page_icon='grid',
            services=services,
        )
        return context

    def post(self, request):
        code = request.POST.get('favorite', '').strip()
        if code:
            current = [value for value in request.COOKIES.get('mp_fav_services', '').split('|') if value]
            if code in current:
                current.remove(code)
            else:
                current.append(code)
            response = redirect('selfservice:services')
            response.set_cookie('mp_fav_services', '|'.join(current[:12]), max_age=365 * 86400, samesite='Lax')
            return response
        return redirect('selfservice:services')


class AppsCenterView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'core/apps.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        term = self.request.GET.get('q', '').strip().lower()

        apps = []
        for app in PORTAL_APPS:
            if app.get('module') and not user.has_module(app['module']):
                continue
            if app.get('capability') and not user.has_cap(app['capability']):
                continue
            item = dict(app)
            try:
                item['url'] = reverse(app['url_name']) if app.get('url_name') else ''
            except NoReverseMatch:
                item['url'] = ''
            apps.append(item)

        if term:
            apps = [
                app for app in apps
                if term in ' '.join([app['name_ar'], app.get('name_en', ''), app['description'], app.get('unit_name', '')]).lower()
            ]

        context.update(
            page_title='مركز التطبيقات',
            page_subtitle='اختر التطبيق الذي تريد الدخول إليه.',
            page_icon='grid',
            apps=apps,
            query=self.request.GET.get('q', ''),
            available_count=sum(1 for app in apps if app['status'] == 'available'),
            soon_count=sum(1 for app in apps if app['status'] != 'available'),
        )
        return context


class AppComingView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'core/app_coming.html'

    def get_context_data(self, **kwargs):
        code = self.kwargs.get('code', '')
        app = next((item for item in PORTAL_APPS if item['code'] == code), None)
        if not app:
            raise PermissionDenied('التطبيق المطلوب غير موجود.')
        context = super().get_context_data(**kwargs)
        context.update(
            page_title=app['name_ar'],
            page_subtitle='هذا التطبيق قيد التطوير وسيتاح قريبًا',
            page_icon=app['icon'],
            app=app,
        )
        return context


class ProfileView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'core/profile.html'

    def get_context_data(self, **kwargs):
        from accounts.models import Employee
        from training.models import Certificate, Nomination, TrainingResult

        user = self.request.user
        employee = Employee.objects.filter(file_number=user.employee_file_number).first() if user.employee_file_number else None
        nominations = Nomination.objects.none()
        results = TrainingResult.objects.none()
        certificates = Certificate.objects.none()
        if user.employee_file_number:
            nominations = Nomination.objects.filter(
                employee_file_number=user.employee_file_number,
            ).select_related('event', 'event__program', 'group').order_by('-created_at')[:20]
            results = TrainingResult.objects.filter(
                employee_file_number=user.employee_file_number,
            ).select_related('event', 'event__program').order_by('-created_at')[:20]
            certificates = Certificate.objects.filter(
                employee_file_number=user.employee_file_number,
            ).select_related('event').order_by('-issued_at')[:20]

        context = super().get_context_data(**kwargs)
        context.update(
            page_title='ملفي الوظيفي',
            page_subtitle='بياناتك الوظيفية وسجلك التدريبي وشهاداتك',
            page_icon='user',
            employee=employee,
            nominations=nominations,
            results=results,
            certificates=certificates,
        )
        return context


class NotificationListView(CapabilityRequiredMixin, ListView):
    capability = Caps.PORTAL
    template_name = 'core/notifications.html'
    context_object_name = 'notifications'
    paginate_by = 30

    def get_queryset(self):
        queryset = Notification.objects.portal(self.request.user).filter(
            archived_at__isnull=self.request.GET.get('archived') != '1')
        params = self.request.GET
        category = params.get('category', '')
        if category in dict(Notification.CATEGORY_CHOICES):
            queryset = queryset.filter(category=category)
        state = params.get('state', 'unread' if params.get('unread') == '1' else '')
        if state in {'unread', 'read'}:
            queryset = queryset.filter(read_at__isnull=state == 'unread')
        if params.get('pending') == '1':
            queryset = queryset.filter(category__in=['Action', 'Queue', 'Escalation'], completed_at__isnull=True)
        term = params.get('q', '').strip()[:200]
        if term:
            queryset = queryset.filter(Q(title__icontains=term) | Q(body__icontains=term))
        if params.get('module'):
            queryset = queryset.filter(module=params['module'])
        for name, lookup in [('from', 'at__date__gte'), ('to', 'at__date__lte')]:
            try:
                value = parse_date(params.get(name, ''))
            except ValueError:
                value = None
            if value:
                queryset = queryset.filter(**{lookup: value})
        return queryset.recent()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='الإشعارات', page_subtitle='الرسائل الموجهة إليك وحالة متابعتها', page_icon='bell',
                       archived_only=self.request.GET.get('archived') == '1',
                       notification_categories=Notification.CATEGORY_CHOICES,
                       notification_modules=Notification.objects.portal(self.request.user).exclude(module='')
                       .order_by('module').values_list('module', flat=True).distinct())
        return context


def notification_response(request, *, notification=None, removed=False, all_read=False):
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': True, 'unread': Notification.objects.inbox(request.user).filter(read_at__isnull=True).count(),
                             'id': notification.pk if notification else None,
                             'read': bool(notification.read_at) if notification else True,
                             'removed': removed, 'all_read': all_read})
    return redirect(safe_redirect_target(request, request.POST.get('next'), reverse('core:notifications')))


class NotificationReadAllView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request):
        Notification.objects.inbox(request.user).filter(read_at__isnull=True).update(read_at=timezone.now())
        return notification_response(request, all_read=True)


class NotificationReadView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request, pk):
        notification = get_object_or_404(Notification.objects.portal(request.user), pk=pk)
        action = request.POST.get('action', 'open')
        if action not in {'open', 'read', 'unread'}:
            return JsonResponse({'error': 'إجراء غير صحيح'}, status=400)
        notification.read_at = None if action == 'unread' else notification.read_at or timezone.now()
        notification.save(update_fields=['read_at'])
        if action == 'open':
            return redirect(safe_redirect_target(request, notification.url, reverse('core:notifications')))
        return notification_response(request, notification=notification)


class NotificationArchiveView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request, pk):
        notification = get_object_or_404(Notification.objects.portal(request.user), pk=pk)
        notification.archived_at = timezone.now()
        notification.save(update_fields=['archived_at'])
        return notification_response(request, notification=notification, removed=True)


class NotificationRestoreView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request, pk):
        notification = get_object_or_404(Notification.objects.portal(request.user), pk=pk)
        notification.archived_at = None
        notification.save(update_fields=['archived_at'])
        return notification_response(request, notification=notification, removed=True)


class NotificationFeedView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'partials/notification_bell.html'

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response


class NotificationArchiveStaleView(CapabilityRequiredMixin, View):
    capability = Caps.ADMIN

    def post(self, request):
        now = timezone.now()
        updated = Notification.objects.filter(archived_at__isnull=True).filter(
            Q(completed_at__lt=now - timedelta(days=7))
            | (Q(read_at__lt=now - timedelta(days=30)) & ~Q(category__in=['Action', 'Queue', 'Escalation']))
        ).update(archived_at=now)
        audit(actor=request.user, action='NotificationsArchived', module='core',
              entity='Notification', details=f'{updated} إشعارًا', request=request)
        messages.success(request, f'تمت أرشفة {updated} إشعارًا قديمًا.' if updated
                         else 'لا توجد إشعارات قديمة تستحق الأرشفة.')
        return redirect('core:notification_templates')


class AuditListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.AUDIT_VIEW
    template_name = 'core/audit.html'
    context_object_name = 'entries'
    table_export_name = 'سجل-التدقيق'
    table_export_title = 'سجل التدقيق'
    table_audit_entity = 'AuditLog'
    table_default_size = 50
    table_max_export = 5000
    table_search_fields = ['username', 'action', 'entity', 'details', 'path']
    table_columns = [
        Column('at', 'التاريخ', filter='none', align='end', sort_field='at', export=lambda e: pdf_datetime(e.at)),
        Column('action', 'الإجراء', filter='select', sort_field='action'),
        Column('module', 'الوحدة', filter='select', sort_field='module'),
        Column('entity', 'الكيان', filter='select', sort_field='entity'),
        Column('username', 'المستخدم', sort_field='username', export=lambda e: e.username or '—'),
        Column('status_code', 'الاستجابة', filter='none', align='end', sort_field='status_code'),
        Column('duration_ms', 'المدة', filter='none', align='end', sort_field='duration_ms', export=lambda e: f'{e.duration_ms or 0} ms'),
        Column('ip', 'IP', filter='none', align='end', export=lambda e: e.ip or '—'),
        Column('details', 'التفاصيل', filter='none', export=lambda e: (e.details or '—')[:200]),
    ]

    def get_base_queryset(self):
        return AuditLog.objects.select_related('actor').order_by('-at')

    def get_column_options(self, column):
        if column.key == 'action':
            values = AuditLog.objects.values_list('action', flat=True).distinct().order_by('action')[:80]
            return [{'value': value, 'label': value} for value in values]
        if column.key == 'module':
            values = AuditLog.objects.exclude(module='').values_list('module', flat=True).distinct().order_by('module')
            return [{'value': value, 'label': value} for value in values]
        if column.key == 'entity':
            values = AuditLog.objects.exclude(entity='').values_list('entity', flat=True).distinct().order_by('entity')[:120]
            return [{'value': value, 'label': value} for value in values]
        return column.options

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='سجل التدقيق',
            page_subtitle='أحدث العمليات المسجلة على البوابة مع الفلاتر والتصدير',
            page_icon='file',
        )
        return context


class SystemHomeView(CapabilityRequiredMixin, TemplateView):
    template_name = 'core/system_home.html'
    any_capabilities = (Caps.ADMIN, Caps.INTEGRATION, Caps.AUDIT_VIEW)

    def get_context_data(self, **kwargs):
        from accounts.models import Role
        from selfservice.models import ServiceRequest
        from training.models import TrainingEvent, TrainingProgram
        from workflow.models import Task

        context = super().get_context_data(**kwargs)
        context.update(
            page_title='مركز إدارة النظام',
            page_subtitle='التحكم في المستخدمين والصلاحيات والبيانات المشتركة والتكامل',
            page_icon='settings',
            stats={
                'users': User.objects.count(),
                'roles': Role.objects.count(),
                'audit': AuditLog.objects.count(),
                'settings': SystemSetting.objects.count(),
                'programs': TrainingProgram.objects.count(),
                'events': TrainingEvent.objects.count(),
                'tasks': Task.objects.open().count(),
                'pending': ServiceRequest.objects.pending().count(),
            },
        )
        return context


class SettingsView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.ADMIN
    template_name = 'core/settings.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        groups = {}
        for setting in SystemSetting.objects.all():
            groups.setdefault(setting.group, []).append(setting)
        context.update(
            page_title='إعدادات النظام',
            page_subtitle='القواعد الإدارية القابلة للتغيير وتطبيقها على المعاملات اللاحقة',
            page_icon='settings',
            groups=groups,
        )
        return context

    def post(self, request):
        updated = 0
        for setting in SystemSetting.objects.all():
            key = f'setting_{setting.pk}'
            if setting.value_type == 'bool':
                value = '1' if request.POST.get(key) == 'on' else '0'
            else:
                if key not in request.POST:
                    continue
                value = request.POST.get(key, '')
            if value != setting.value:
                old = setting.value
                setting.value = value
                setting.save(update_fields=['value', 'updated_at'])
                audit(actor=request.user, action='SettingUpdated', module='system-admin',
                      entity='SystemSetting', entity_id=setting.pk, details=setting.key,
                      request=request, old_values={'value': old}, new_values={'value': value})
                updated += 1
        messages.success(request, f'تم تحديث {updated} إعدادًا.' if updated else 'لا توجد تغييرات.')
        return redirect('core:settings')


class ReferenceListView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.ADMIN
    template_name = 'core/reference.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        groups = {}
        for item in ReferenceItem.objects.all():
            groups.setdefault(item.set, []).append(item)
        context.update(
            page_title='القوائم المرجعية',
            page_subtitle='مصادر الاحتياج وأسباب التبرير وغيرها من القوائم القابلة للإدارة',
            page_icon='list',
            groups=groups,
        )
        return context

    def post(self, request):
        action = request.POST.get('action', 'create')
        if action == 'delete':
            item = get_object_or_404(ReferenceItem, pk=request.POST.get('id'))
            audit(actor=request.user, action='ReferenceDeleted', module='system-admin',
                  entity='ReferenceItem', entity_id=item.pk, details=item.name, request=request)
            item.delete()
            messages.success(request, 'تم حذف البند المرجعي.')
        else:
            set_name = request.POST.get('set', '').strip()
            name = request.POST.get('name', '').strip()
            if not set_name or not name:
                messages.error(request, 'أدخل المجموعة والاسم.')
            else:
                import re as _re
                prefix = _re.sub(r'[^A-Za-z0-9]', '', set_name)[:12].upper() or 'REF'
                seq = ReferenceItem.objects.filter(set=set_name).count() + 1
                code = ''
                while not code or ReferenceItem.objects.filter(set=set_name, code=code).exists():
                    code = f'{prefix}-{seq:03d}'
                    seq += 1
                item, created = ReferenceItem.objects.update_or_create(
                    set=set_name, code=code, defaults={'name': name, 'is_active': request.POST.get('is_active') == 'on'},
                )
                audit(actor=request.user, action='ReferenceSaved', module='system-admin',
                      entity='ReferenceItem', entity_id=item.pk, details=item.name, request=request)
                messages.success(request, 'تم حفظ البند المرجعي.')
        return redirect('core:reference')


class GeographyView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.ADMIN
    template_name = 'core/geography.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        governorates = list(
            Governorate.objects.prefetch_related('cities').annotate(city_count=Count('cities'))
        )
        selected = None
        selected_id = self.request.GET.get('gov', '')
        if selected_id.isdigit():
            selected = next((row for row in governorates if row.pk == int(selected_id)), None)
        if selected is None and governorates:
            selected = governorates[0]
        context.update(
            page_title='المحافظات والمدن',
            page_subtitle='البيانات الجغرافية المستخدمة في مراكز التدريب',
            page_icon='globe',
            governorates=governorates,
            selected_governorate=selected,
            cities=City.objects.filter(governorate=selected).order_by('name') if selected else [],
        )
        return context

    def post(self, request):
        action = request.POST.get('action', '')
        if action == 'governorate':
            name = request.POST.get('name', '').strip()
            if name:
                seq = Governorate.objects.count() + 1
                code = ''
                while not code or Governorate.objects.filter(code=code).exists():
                    code = f'GOV-{seq:03d}'
                    seq += 1
                Governorate.objects.update_or_create(code=code, defaults={'name': name})
                messages.success(request, 'تم حفظ المحافظة.')
            else:
                messages.error(request, 'أدخل اسم المحافظة.')
        elif action == 'city':
            governorate = get_object_or_404(Governorate, pk=request.POST.get('governorate'))
            name = request.POST.get('name', '').strip()
            if name:
                City.objects.update_or_create(governorate=governorate, name=name)
                messages.success(request, 'تم حفظ المدينة.')
            else:
                messages.error(request, 'أدخل اسم المدينة.')
        elif action == 'delete_city':
            City.objects.filter(pk=request.POST.get('id')).delete()
            messages.success(request, 'تم حذف المدينة.')
        return redirect('core:geography')


class NotificationTemplateListView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.ADMIN
    template_name = 'core/notification_templates.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        external = Notification.objects.exclude(channel__in=['Portal', 'EmployeeApp'])
        context.update(
            page_title='قوالب الإشعارات',
            page_subtitle='نصوص الرسائل والتنبيهات القابلة للإدارة',
            page_icon='mail',
            templates=NotificationTemplate.objects.all(),
            edit=get_object_or_404(NotificationTemplate, pk=self.request.GET['edit']) if self.request.GET.get('edit', '').isdigit() else None,
            external_notifications=external.select_related('user').order_by('-at')[:30],
            pending_external=external.filter(status='Pending', attempts__lt=MAX_ATTEMPTS).count(),
            max_attempts=MAX_ATTEMPTS,
        )
        return context

    def post(self, request):
        if request.POST.get('action') == 'delete':
            template = get_object_or_404(NotificationTemplate, pk=request.POST.get('id'))
            code = template.code
            template.delete()
            audit(actor=request.user, action='TemplateDeleted', module='system-admin',
                  entity='NotificationTemplate', entity_id=request.POST.get('id'),
                  details=code, request=request, severity='warning')
            messages.success(request, 'تم حذف قالب الإشعار.')
            return redirect('core:notification_templates')
        template_id = request.POST.get('id', '')
        values = {
            'name': request.POST.get('name', '').strip(),
            'channel': request.POST.get('channel', 'Portal'),
            'subject': request.POST.get('subject', '').strip(),
            'body': request.POST.get('body', '').strip(),
            'variables': request.POST.get('variables', '').strip(),
            'is_active': request.POST.get('is_active') == 'on',
        }
        if not values['subject'] or not values['body']:
            messages.error(request, 'أدخل الموضوع والنص.')
            return redirect('core:notification_templates')
        candidate = NotificationTemplate(code='validation', **values)
        try:
            candidate.full_clean(exclude=['code'])
            if values['channel'] not in dict(Notification.CHANNEL_CHOICES):
                raise ValidationError('اختر قناة إرسال صحيحة.')
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
            return redirect('core:notification_templates')
        if template_id.isdigit():
            template = get_object_or_404(NotificationTemplate, pk=template_id)
            for key, value in values.items():
                setattr(template, key, value)
            template.save()
            action = 'TemplateUpdated'
        else:
            seq = NotificationTemplate.objects.count() + 1
            code = ''
            while not code or NotificationTemplate.objects.filter(code=code).exists():
                code = f'TPL-{seq:04d}'
                seq += 1
            values['code'] = code
            template = NotificationTemplate.objects.create(**values)
            action = 'TemplateCreated'
        audit(actor=request.user, action=action, module='system-admin',
              entity='NotificationTemplate', entity_id=template.pk, details=template.code, request=request)
        messages.success(request, 'تم حفظ القالب.')
        return redirect('core:notification_templates')


class NotificationDispatchView(CapabilityRequiredMixin, View):
    capability = Caps.ADMIN

    def post(self, request):
        sent, failed = deliver_pending()
        audit(actor=request.user, action='NotificationsDispatched', module='system-admin',
              entity='Notification', details=f'أُرسل {sent} · فشل {failed}', request=request)
        if sent or failed:
            messages.success(request, f'تم تسليم {sent} إشعارًا وتعذر تسليم {failed}.')
        else:
            messages.info(request, 'لا توجد إشعارات خارجية معلّقة قابلة للتسليم.')
        return redirect('core:notification_templates')


class NotificationRetryView(CapabilityRequiredMixin, View):
    capability = Caps.ADMIN

    def post(self, request, pk):
        notification = get_object_or_404(Notification, pk=pk)
        if notification.status == 'Sent' or notification.channel in {'Portal', 'EmployeeApp'}:
            messages.info(request, 'الإشعار مسلّم بالفعل أو لا يحتاج إعادة إرسال خارجية.')
            return redirect('core:notification_templates')
        if notification.attempts >= MAX_ATTEMPTS:
            messages.error(request, 'وصل الإشعار إلى الحد الأقصى للمحاولات؛ راجع سبب فشل التسليم.')
            return redirect('core:notification_templates')
        previous = notification.status
        delivered = deliver(notification)
        audit(actor=request.user, action='NotificationRetried', module='system-admin',
              entity='Notification', entity_id=notification.pk,
              details=f'{notification.channel} · {previous} → {notification.status}',
              request=request, severity='info' if delivered else 'warning')
        if delivered:
            messages.success(request, 'تم تسليم الإشعار.')
        else:
            messages.error(request, f'تعذر التسليم: {notification.error}')
        return redirect('core:notification_templates')


class IntegrationView(CapabilityRequiredMixin, TemplateView):
    template_name = 'core/integration.html'
    any_capabilities = (Caps.INTEGRATION, Caps.ADMIN)

    def get_context_data(self, **kwargs):
        from sap.client import SapClient
        from training.models import SapSyncLog, SapTransferLog

        client = SapClient()
        health = client.health()
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='تكامل SAP',
            page_subtitle='حالة الاتصال ومزامنة البيانات وترحيل النتائج',
            page_icon='link',
            health=health,
            sync_logs=SapSyncLog.objects.order_by('-started_at')[:20],
            transfer_logs=SapTransferLog.objects.select_related('result').order_by('-created_at')[:20],
            pending_transfers=SapTransferLog.objects.filter(status='Pending').count(),
            failed_transfers=SapTransferLog.objects.filter(status='Failed').count(),
        )
        return context

    def post(self, request):
        from sap.client import SapClient
        from sap.sync import (
            sync_coordinators, sync_employees, sync_jobs, sync_org_units, sync_trainers,
        )

        action = request.POST.get('action', '')
        client = SapClient()
        sync_actions = {
            'sync-org-units': (sync_org_units, 'وحدة تنظيمية', 'جديدة', 'محدثة'),
            'sync-employees': (sync_employees, 'موظفًا', 'جديد', 'محدث'),
            'sync-jobs': (sync_jobs, 'مسمى وظيفي', 'جديد', 'محدث'),
            'sync-trainers': (sync_trainers, 'مدربًا', 'جديد', 'محدث'),
            'sync-coordinators': (sync_coordinators, 'منسقًا', 'جديد', 'محدث'),
        }
        if action == 'sync-all':
            failures = []
            pulled = 0
            for sync_fn, _label, _new, _updated in sync_actions.values():
                result, log = sync_fn(client, actor=request.user, request=request)
                if result.ok:
                    pulled += log.received
                else:
                    failures.append(result.error)
            if failures:
                messages.warning(request, f'تمت مزامنة {pulled} سجلًا، وتعذر إكمال: {failures[0]}')
            else:
                messages.success(request, f'تمت مزامنة {pulled} سجلًا من SAP: الوحدات والموظفون والوظائف والمدربون والمنسقون.')
        elif action in sync_actions:
            sync_fn, label, created_label, updated_label = sync_actions[action]
            result, log = sync_fn(client, actor=request.user, request=request)
            if result.ok:
                messages.success(
                    request,
                    f'تم سحب {log.received} {label}: {log.created} {created_label} و{log.updated} {updated_label}.',
                )
            else:
                messages.error(request, result.error)
        elif action in {'transfer-results', 'retry-failed'}:
            from sap.transfer import transfer_pending

            failed_only = action == 'retry-failed'
            sent, failed = transfer_pending(client, actor=request.user, request=request,
                                            failed_only=failed_only)
            label = 'إعادة محاولة' if failed_only else 'ترحيل'
            if failed:
                messages.warning(request, f'تم {label} {sent} سجلًا، وفشل {failed}. راجع سجل الترحيل.')
            elif sent:
                messages.success(request, f'تم {label} {sent} سجلًا إلى SAP.')
            else:
                messages.info(request, 'لا توجد سجلات في هذه الحالة للترحيل.')
        else:
            messages.error(request, 'إجراء غير معروف.')
        return redirect('core:integration')


def health(request):
    return JsonResponse({'status': 'ok', 'time': timezone.now().isoformat()})
