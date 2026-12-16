from datetime import timedelta
from urllib.parse import unquote, urlparse

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from core.modals import ModalFormMixin
from core.services import audit, client_ip, safe_redirect_target
from core.table import Column, TableMixin

from .forms import LoginForm, PortalPasswordChangeForm, RoleForm, UserForm
from .models import LoginAttempt, OrgUnit, Role, User
from .permissions import Caps, CapabilityRequiredMixin

LOGIN_WINDOW_MINUTES = 15
LOGIN_MAX_ATTEMPTS = 5


def guard_role_escalation(actor, form):
    """يمنع من ليس سوبر يوزر من منح دور مدير المنظومة (تصعيد صلاحيات)."""
    if actor.is_superuser:
        return
    roles = form.cleaned_data.get('roles') or []
    if any(Caps.ADMIN in (role.capabilities or []) for role in roles):
        raise PermissionDenied('لا تملك صلاحية منح دور مدير المنظومة. راجع المدير الأعلى.')


class LoginView(View):
    template_name = 'accounts/login.html'

    @staticmethod
    def _safe_next(request):
        """يعيد وجهة next الآمنة فقط (نفس المضيف) ويتجاهل الروابط الخارجية أو اللوجين نفسه."""
        target = unquote((request.POST.get('next') or request.GET.get('next') or '').strip())
        if not target:
            return ''
        path = urlparse(target).path.rstrip('/')
        if path == reverse('accounts:login').rstrip('/'):
            return ''
        return safe_redirect_target(request, target, '')

    def get(self, request):
        target = self._safe_next(request)
        if request.user.is_authenticated:
            return redirect(target or 'core:home')
        return render(request, self.template_name, {
            'form': LoginForm(),
            'next': target,
            'year': timezone.localdate().year,
        })

    def post(self, request):
        form = LoginForm(request.POST)
        context = {'form': form, 'next': self._safe_next(request),
                   'year': timezone.localdate().year}
        if not form.is_valid():
            return render(request, self.template_name, context, status=400)

        username = form.cleaned_data['username'].strip()
        password = form.cleaned_data['password']
        ip_address = client_ip(request)
        since = timezone.now() - timedelta(minutes=LOGIN_WINDOW_MINUTES)
        recent = LoginAttempt.objects.filter(successful=False, at__gte=since)
        username_failures = recent.filter(username__iexact=username).count()
        ip_failures = recent.filter(ip=ip_address).count() if ip_address else 0

        if max(username_failures, ip_failures) >= LOGIN_MAX_ATTEMPTS:
            audit(action='LoginBlocked', username=username, request=request)
            form.add_error(None, f'تم إيقاف المحاولات مؤقتًا لتكرار كلمة المرور الخاطئة. حاول بعد {LOGIN_WINDOW_MINUTES} دقيقة.')
            return render(request, self.template_name, context, status=429)

        user = authenticate(request, username=username, password=password)
        if user is None:
            LoginAttempt.objects.create(username=username, ip=ip_address, successful=False)
            audit(action='LoginFailed', username=username, request=request)
            form.add_error(None, 'اسم المستخدم أو كلمة المرور غير صحيحة')
            return render(request, self.template_name, context, status=401)

        if not user.has_cap(Caps.PORTAL):
            LoginAttempt.objects.create(username=username, ip=ip_address, successful=True)
            audit(actor=user, action='LoginDenied', request=request)
            raise PermissionDenied('هذا الحساب غير مخوّل بالدخول إلى البوابة. راجع مسؤول النظام.')

        login(request, user)
        LoginAttempt.objects.create(username=username, ip=ip_address, successful=True)
        audit(actor=user, action='Login', request=request)

        target = self._safe_next(request)
        return redirect(target or 'core:home')


class LogoutView(View):
    def post(self, request):
        if request.user.is_authenticated:
            audit(actor=request.user, action='Logout', request=request)
        logout(request)
        return HttpResponseRedirect(reverse('accounts:login'))


class PortalPasswordChangeView(CapabilityRequiredMixin, PasswordChangeView):
    capability = Caps.PORTAL
    template_name = 'accounts/password.html'
    form_class = PortalPasswordChangeForm
    success_url = reverse_lazy('core:home')

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='PasswordChanged', entity='User', entity_id=self.request.user.pk,
              request=self.request)
        messages.success(self.request, 'تم تغيير كلمة المرور بنجاح.')
        return response


class UserListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.ADMIN
    template_name = 'accounts/users.html'
    context_object_name = 'users'
    table_export_name = 'المستخدمون'
    table_export_title = 'المستخدمون'
    table_audit_entity = 'User'
    table_search_fields = ['full_name', 'username', 'employee_file_number']
    table_columns = [
        Column('user', 'المستخدم', filter_field=['full_name', 'username'], sort_field='full_name',
               export=lambda u: u.display_name, sub=lambda u: u.username),
        Column('employee_file_number', 'الرقم الوظيفي', align='end', sort_field='employee_file_number'),
        Column('org_unit', 'الوحدة', filter='select', filter_field='org_unit_id', cast='int',
               sort_field='org_unit__name', export=lambda u: u.org_unit.name if u.org_unit else ''),
        Column('roles', 'الأدوار', filter='select', filter_field='roles__id', cast='int',
               export=lambda u: '، '.join(r.name for r in u.roles.all())),
        Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
               options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'موقوف'}],
               export=lambda u: 'نشط' if u.is_active else 'موقوف',
               tone=lambda u: 'ok' if u.is_active else 'muted'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_row_actions(self, obj):
        return [{'label': 'تعديل', 'icon': 'edit', 'tone': '',
                 'url': reverse('accounts:user_edit', args=[obj.pk]), 'modal': True}]

    def get_base_queryset(self):
        queryset = User.objects.select_related('org_unit').prefetch_related('roles').order_by('username')
        if not self.request.user.is_superuser:
            queryset = queryset.exclude(is_superuser=True)
        return queryset

    def get_column_options(self, column):
        if column.key == 'org_unit':
            return [{'value': str(u.pk), 'label': u.name}
                    for u in OrgUnit.objects.filter(is_active=True).order_by('name')]
        if column.key == 'roles':
            return [{'value': str(r.pk), 'label': r.name} for r in Role.objects.order_by('name')]
        return column.options

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='المستخدمون', page_subtitle='إدارة حسابات البوابة وأدوارها')
        return context


class UserCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.ADMIN
    model = User
    form_class = UserForm
    template_name = 'accounts/user_form.html'
    fragment_template = 'accounts/partials/user_form_fragment.html'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['create'] = True
        return kwargs

    def form_valid(self, form):
        guard_role_escalation(self.request.user, form)
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', entity='User', entity_id=self.object.pk, request=self.request)
        messages.success(self.request, 'تم إنشاء المستخدم.')
        return response

    def get_success_url(self):
        return reverse('accounts:users')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='مستخدم جديد', page_subtitle='إنشاء حساب وربطه بالأدوار والوحدة التنظيمية')
        return context


class UserUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.ADMIN
    model = User
    form_class = UserForm
    template_name = 'accounts/user_form.html'
    fragment_template = 'accounts/partials/user_form_fragment.html'

    def get_queryset(self):
        queryset = super().get_queryset()
        if not self.request.user.is_superuser:
            queryset = queryset.exclude(is_superuser=True)
        return queryset

    def form_valid(self, form):
        guard_role_escalation(self.request.user, form)
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Update', entity='User', entity_id=self.object.pk, request=self.request)
        messages.success(self.request, 'تم تحديث بيانات المستخدم.')
        return response

    def get_success_url(self):
        return reverse('accounts:users')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل مستخدم', page_subtitle=self.object.display_name)
        return context


class RoleListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.ADMIN
    template_name = 'accounts/roles.html'
    context_object_name = 'roles'
    table_export_name = 'الأدوار'
    table_export_title = 'الأدوار والصلاحيات'
    table_audit_entity = 'Role'
    table_search_fields = ['name', 'code', 'description']
    table_columns = [
        Column('name', 'الدور', sort_field='name', sub=lambda r: r.description),
        Column('code', 'الكود', align='end', sort_field='code'),
        Column('scope', 'النطاق', filter='select', sort_field='scope',
               options=[{'value': 'Global', 'label': 'عام'}, {'value': 'Org', 'label': 'وحدة تنظيمية'}],
               export=lambda r: 'عام' if r.scope == 'Global' else 'وحدة تنظيمية',
               tone=lambda r: 'info' if r.scope == 'Global' else 'muted'),
        Column('capabilities', 'القدرات', filter='none', align='center', export=lambda r: len(r.capabilities)),
        Column('modules', 'الوحدات', filter='none', align='center', export=lambda r: len(r.modules)),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_row_actions(self, obj):
        return [{'label': 'تعديل', 'icon': 'edit', 'tone': '',
                 'url': reverse('accounts:role_edit', args=[obj.pk]), 'modal': True}]

    def get_base_queryset(self):
        return Role.objects.order_by('name')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='الأدوار والصلاحيات', page_subtitle='مصفوفة القدرات الممنوحة لكل دور')
        return context


class RoleCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.ADMIN
    model = Role
    form_class = RoleForm
    template_name = 'accounts/role_form.html'
    fragment_template = 'accounts/partials/role_form_fragment.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', entity='Role', entity_id=self.object.pk, request=self.request)
        messages.success(self.request, 'تم إنشاء الدور.')
        return response

    def get_success_url(self):
        return reverse('accounts:roles')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='دور جديد', page_subtitle='حدّد القدرات والوحدات التي يمنحها الدور')
        return context


class RoleUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.ADMIN
    model = Role
    form_class = RoleForm
    template_name = 'accounts/role_form.html'
    fragment_template = 'accounts/partials/role_form_fragment.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Update', entity='Role', entity_id=self.object.pk, request=self.request)
        messages.success(self.request, 'تم تحديث الدور.')
        return response

    def get_success_url(self):
        return reverse('accounts:roles')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل دور', page_subtitle=self.object.name)
        return context


class AdminHubView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.ADMIN
    template_name = 'accounts/admin_hub.html'

    def get_context_data(self, **kwargs):
        from core.models import AuditLog
        from selfservice.models import ServiceRequest
        from workflow.models import Task

        user = self.request.user
        users = User.objects if user.is_superuser else User.objects.exclude(is_superuser=True)
        tiles = [
            {
                'title': 'المستخدمون والصلاحيات', 'icon': 'users', 'tone': 'green',
                'subtitle': 'إنشاء الحسابات وربطها بالأدوار والوحدات التنظيمية وضبط نطاق الوصول.',
                'url': reverse('accounts:users'), 'count': users.count(), 'unit': 'مستخدم',
            },
            {
                'title': 'الأدوار والصلاحيات', 'icon': 'shield', 'tone': 'gold',
                'subtitle': 'مصفوفة القدرات والوحدات الممنوحة لكل دور في البوابة.',
                'url': reverse('accounts:roles'), 'count': Role.objects.count(), 'unit': 'دور',
            },
        ]
        if user.has_cap(Caps.AUDIT_VIEW):
            tiles.append({
                'title': 'سجل التدقيق', 'icon': 'clock', 'tone': 'blue',
                'subtitle': 'تتبع العمليات الحساسة ومن قام بها ومتى وعلى أي كيان.',
                'url': reverse('core:audit'), 'count': AuditLog.objects.count(), 'unit': 'سجل',
            })
        if user.has_cap(Caps.REQUEST_MANAGE):
            tiles.append({
                'title': 'اعتماد الطلبات', 'icon': 'usercheck', 'tone': 'teal',
                'subtitle': 'مراجعة طلبات الخدمات الذاتية واتخاذ قرار الاعتماد عليها.',
                'url': reverse('selfservice:queue'), 'count': ServiceRequest.objects.pending_for(user).count(),
                'unit': 'بانتظار الاعتماد',
            })
        if user.has_cap(Caps.TASK_MANAGE):
            tiles.append({
                'title': 'طابور المهام', 'icon': 'list', 'tone': 'plum',
                'subtitle': 'متابعة مهام دورات العمل المسندة للأدوار والوحدات وإنجازها.',
                'url': reverse('workflow:queue'), 'count': Task.objects.in_scope(user).open().count(), 'unit': 'مهمة مفتوحة',
            })
        if user.is_superuser:
            tiles.append({
                'title': 'إدارة جانغو', 'icon': 'settings', 'tone': 'slate',
                'subtitle': 'الإدارة المتقدمة للبيانات والجداول لمديري النظام الأعلى فقط.',
                'url': '/admin/', 'count': '—', 'unit': 'إدارة متقدمة',
            })
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='بوابة الإدارة',
            page_subtitle='الدخول المباشر إلى التطبيقات الإدارية',
            tiles=tiles,
            user_count=users.count(),
            role_count=Role.objects.count(),
            can_audit=user.has_cap(Caps.AUDIT_VIEW),
        )
        return context
