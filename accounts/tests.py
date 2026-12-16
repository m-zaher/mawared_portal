from django.test import TestCase
from django.urls import reverse

from .forms import RoleForm
from .models import Role, User
from .permissions import Caps


def make_role(code, capabilities, modules=('portal',), scope=Role.SCOPE_GLOBAL):
    return Role.objects.create(
        code=code, name=code, scope=scope,
        capabilities=list(capabilities), modules=list(modules),
    )


def make_user(username, role=None, org=None, **extra):
    user = User.objects.create_user(username=username, password='Str0ngPass!2026', org_unit=org, **extra)
    if role is not None:
        user.roles.add(role)
    return user


class CapabilityResolutionTests(TestCase):
    def test_capability_requires_its_module(self):
        role = make_role('PortalOnly', [Caps.REQUEST_SUBMIT], modules=[])
        user = make_user('no-module', role)
        self.assertFalse(user.has_cap(Caps.REQUEST_SUBMIT))

        granted = make_user('with-module', make_role('PortalReady', [Caps.REQUEST_SUBMIT], modules=['portal']))
        self.assertTrue(granted.has_cap(Caps.REQUEST_SUBMIT))

    def test_system_capability_requires_system_module(self):
        self.assertFalse(make_user('portal-admin', make_role('PortalAdmin', [Caps.ADMIN], modules=['portal'])).has_cap(Caps.ADMIN))
        self.assertTrue(make_user('system-admin', make_role('SystemAdmin', [Caps.ADMIN], modules=['system-admin'])).has_cap(Caps.ADMIN))

    def test_unknown_capability_is_never_granted(self):
        user = make_user('plain', make_role('Plain', [Caps.PORTAL], modules=['portal']))
        self.assertFalse(user.has_cap('workflow.unknown'))
        self.assertTrue(user.has_cap(Caps.PORTAL))

    def test_superuser_bypasses_role_matrix(self):
        root = User.objects.create_superuser('root', password='Str0ngPass!2026')
        self.assertTrue(root.has_cap(Caps.ADMIN))
        self.assertTrue(root.has_cap(Caps.PORTAL))
        self.assertTrue(root.has_module('system-admin'))
        self.assertTrue(root.is_global)

    def test_role_form_rejects_capability_without_module(self):
        form = RoleForm(data={
            'code': 'Broken', 'name': 'Broken', 'scope': Role.SCOPE_ORG,
            'capabilities': [Caps.ADMIN], 'modules': ['portal'],
        })
        self.assertFalse(form.is_valid())
        self.assertIn('modules', form.errors)


class PortalAccessTests(TestCase):
    def test_user_without_module_is_denied_portal_screens(self):
        user = make_user('blocked', make_role('Broken', [Caps.PORTAL], modules=[]))
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('core:home')).status_code, 403)
        self.assertEqual(self.client.get(reverse('core:notifications')).status_code, 403)

    def test_portal_member_reaches_dashboard_and_notifications(self):
        user = make_user('employee', make_role('Employee', [Caps.PORTAL], modules=['portal']))
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('core:home')).status_code, 200)
        self.assertEqual(self.client.get(reverse('core:notifications')).status_code, 200)

    def test_inactive_user_cannot_log_in(self):
        make_user('retired', make_role('Retired', [Caps.PORTAL], modules=['portal']), is_active=False)
        response = self.client.post(reverse('accounts:login'), {'username': 'retired', 'password': 'Str0ngPass!2026'})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_user_without_portal_capability_cannot_log_in(self):
        make_user('outsider', make_role('Outsider', [], modules=[]))
        response = self.client.post(reverse('accounts:login'), {'username': 'outsider', 'password': 'Str0ngPass!2026'})
        self.assertEqual(response.status_code, 403)


class AdministrationTests(TestCase):
    def test_user_management_requires_admin_capability(self):
        user = make_user('hr', make_role('Hr', [Caps.PORTAL], modules=['portal']))
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('accounts:users')).status_code, 403)
        self.assertEqual(self.client.get(reverse('accounts:roles')).status_code, 403)

    def test_portal_admin_lists_users_but_not_superusers(self):
        admin_role = make_role('Admin', [Caps.PORTAL, Caps.ADMIN], modules=['portal', 'system-admin'])
        admin = make_user('portal-admin', admin_role)
        root = User.objects.create_superuser('root', password='Str0ngPass!2026')
        self.client.force_login(admin)
        response = self.client.get(reverse('accounts:users'))
        self.assertEqual(response.status_code, 200)
        listed = {user.username for user in response.context['users']}
        self.assertIn('portal-admin', listed)
        self.assertNotIn(root.username, listed)
        self.assertEqual(self.client.get(reverse('accounts:user_edit', args=[root.pk])).status_code, 404)

    def test_django_admin_is_superuser_only(self):
        staff = make_user('staffer', make_role('Staffer', [Caps.PORTAL], modules=['portal']), is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get('/admin/').status_code, 302)

        root = User.objects.create_superuser('root', password='Str0ngPass!2026')
        self.client.force_login(root)
        self.assertEqual(self.client.get('/admin/').status_code, 200)


class RoleEscalationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_role = make_role(
            'Admin', [Caps.PORTAL, Caps.ADMIN], modules=['portal', 'system-admin'],
        )
        cls.admin = make_user('portal-admin', cls.admin_role)

    def test_non_superuser_cannot_grant_admin_role(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('accounts:user_create'), {
            'username': 'escalated',
            'full_name': 'محاولة تصعيد',
            'password1': 'Str0ngPass!2026',
            'password2': 'Str0ngPass!2026',
            'roles': [self.admin_role.pk],
            'is_active': 'on',
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username='escalated').exists())

    def test_superuser_can_grant_admin_role(self):
        root = User.objects.create_superuser('root', password='Str0ngPass!2026')
        self.client.force_login(root)
        response = self.client.post(reverse('accounts:user_create'), {
            'username': 'new-admin',
            'full_name': 'مدير جديد',
            'password1': 'Str0ngPass!2026',
            'password2': 'Str0ngPass!2026',
            'roles': [self.admin_role.pk],
            'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username='new-admin', roles=self.admin_role).exists())
