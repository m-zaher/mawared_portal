from django.test import TestCase
from django.urls import reverse

from accounts.models import OrgUnit, Role, User
from accounts.permissions import Caps

from .models import Task

MANAGER_CAPS = [Caps.PORTAL, Caps.TASK_VIEW, Caps.TASK_MANAGE]
EMPLOYEE_CAPS = [Caps.PORTAL, Caps.TASK_VIEW]


def make_role(code, capabilities, scope):
    return Role.objects.create(
        code=code, name=code, scope=scope,
        capabilities=list(capabilities), modules=['portal'],
    )


def make_user(username, role, org):
    user = User.objects.create_user(username=username, password='Str0ngPass!2026', org_unit=org)
    user.roles.add(role)
    return user


class TaskScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = OrgUnit.objects.create(code='A', name='إدارة أ')
        cls.org_b = OrgUnit.objects.create(code='B', name='إدارة ب')
        cls.employee_role = make_role('Employee', EMPLOYEE_CAPS, Role.SCOPE_ORG)
        cls.unit_manager_role = make_role('UnitManager', MANAGER_CAPS, Role.SCOPE_ORG)
        cls.global_manager_role = make_role('GlobalManager', MANAGER_CAPS, Role.SCOPE_GLOBAL)

        cls.requester_a = make_user('requester-a', cls.employee_role, cls.org_a)
        cls.requester_b = make_user('requester-b', cls.employee_role, cls.org_b)
        cls.employee_a = make_user('employee-a', cls.employee_role, cls.org_a)
        cls.manager_a = make_user('manager-a', cls.unit_manager_role, cls.org_a)
        cls.manager_global = make_user('manager-global', cls.global_manager_role, cls.org_a)

        cls.task_a = Task.objects.create(title='مهمة أ', assignee_role='Employee', requester=cls.requester_a)
        cls.task_b = Task.objects.create(title='مهمة ب', assignee_role='Employee', requester=cls.requester_b)
        cls.task_direct = Task.objects.create(title='مهمة مباشرة', assignee=cls.manager_a, requester=cls.requester_a)

    def test_unit_manager_queue_is_scoped_to_own_org(self):
        self.client.force_login(self.manager_a)
        response = self.client.get(reverse('workflow:queue'))
        self.assertEqual(response.status_code, 200)
        titles = {task.title for task in response.context['tasks']}
        self.assertEqual(titles, {'مهمة أ', 'مهمة مباشرة'})

    def test_global_manager_queue_sees_every_open_task(self):
        self.client.force_login(self.manager_global)
        response = self.client.get(reverse('workflow:queue'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['tasks']), 3)

    def test_employee_cannot_open_task_queue(self):
        self.client.force_login(self.employee_a)
        self.assertEqual(self.client.get(reverse('workflow:queue')).status_code, 403)

    def test_role_member_completes_role_assigned_task(self):
        self.client.force_login(self.employee_a)
        response = self.client.post(reverse('workflow:complete', args=[self.task_a.pk]))
        self.assertEqual(response.status_code, 302)
        self.task_a.refresh_from_db()
        self.assertEqual(self.task_a.status, Task.DONE)

    def test_unrelated_employee_cannot_complete_task(self):
        self.client.force_login(self.employee_a)
        response = self.client.post(reverse('workflow:complete', args=[self.task_direct.pk]))
        self.assertEqual(response.status_code, 403)
        self.task_direct.refresh_from_db()
        self.assertEqual(self.task_direct.status, Task.OPEN)

    def test_completion_requires_task_view_capability(self):
        outsider_role = make_role('PortalOnly', [Caps.PORTAL], Role.SCOPE_ORG)
        outsider = make_user('portal-only', outsider_role, self.org_a)
        self.client.force_login(outsider)
        self.assertEqual(self.client.post(reverse('workflow:complete', args=[self.task_a.pk])).status_code, 403)

    def test_org_manager_cannot_complete_task_outside_scope(self):
        self.client.force_login(self.manager_a)
        self.assertEqual(self.client.post(reverse('workflow:complete', args=[self.task_b.pk])).status_code, 403)

    def test_global_manager_completes_any_task(self):
        self.client.force_login(self.manager_global)
        response = self.client.post(reverse('workflow:complete', args=[self.task_b.pk]))
        self.assertEqual(response.status_code, 302)
        self.task_b.refresh_from_db()
        self.assertEqual(self.task_b.status, Task.DONE)

    def test_org_manager_cancels_only_tasks_in_scope(self):
        self.client.force_login(self.manager_a)
        self.assertEqual(self.client.post(reverse('workflow:cancel', args=[self.task_b.pk])).status_code, 404)
        response = self.client.post(reverse('workflow:cancel', args=[self.task_a.pk]))
        self.assertEqual(response.status_code, 302)
        self.task_a.refresh_from_db()
        self.assertEqual(self.task_a.status, Task.CANCELLED)

    def test_employee_cannot_cancel_tasks(self):
        self.client.force_login(self.employee_a)
        self.assertEqual(self.client.post(reverse('workflow:cancel', args=[self.task_a.pk])).status_code, 403)

    def test_task_actions_require_login(self):
        response = self.client.post(reverse('workflow:complete', args=[self.task_a.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response['Location'])
