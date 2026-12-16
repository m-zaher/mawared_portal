from django.test import TestCase
from django.urls import reverse

from accounts.models import OrgUnit, Role, User
from accounts.permissions import Caps

from workflow.models import Task

from .models import RequestType, ServiceRequest
from .services import submit_request


def make_role(code, capabilities, scope=Role.SCOPE_ORG):
    return Role.objects.create(
        code=code, name=code, scope=scope,
        capabilities=list(capabilities), modules=['portal'],
    )


def make_user(username, role, org):
    user = User.objects.create_user(username=username, password='Str0ngPass!2026', org_unit=org)
    user.roles.add(role)
    return user


class RequestWorkflowAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = OrgUnit.objects.create(code='A', name='إدارة أ')
        cls.org_b = OrgUnit.objects.create(code='B', name='إدارة ب')
        employee = make_role('Employee', [Caps.PORTAL, Caps.REQUEST_SUBMIT])
        manager = make_role('Manager', [Caps.PORTAL, Caps.REQUEST_MANAGE])
        cls.owner = make_user('owner', employee, cls.org_a)
        cls.colleague = make_user('colleague', employee, cls.org_a)
        cls.manager_a = make_user('manager-a', manager, cls.org_a)
        cls.manager_b = make_user('manager-b', manager, cls.org_b)
        cls.request_type = RequestType.objects.create(
            code='leave', name='طلب إجازة', approver_role='Manager', sla_days=3,
        )

    def make_request(self, status=ServiceRequest.DRAFT):
        return ServiceRequest.objects.create(
            requester=self.owner, request_type=self.request_type,
            subject='إجازة اعتيادية', details='خمسة أيام اعتبارًا من 10 نوفمبر.',
            status=status,
        )

    def submit(self, request_obj):
        submit_request(request_obj, self.owner)
        request_obj.refresh_from_db()
        return request_obj

    def test_owner_submits_own_draft(self):
        request_obj = self.make_request()
        self.client.force_login(self.owner)
        response = self.client.post(reverse('selfservice:submit', args=[request_obj.pk]))
        self.assertEqual(response.status_code, 302)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.SUBMITTED)

    def test_other_employee_cannot_submit_request(self):
        request_obj = self.make_request()
        self.client.force_login(self.colleague)
        response = self.client.post(reverse('selfservice:submit', args=[request_obj.pk]))
        self.assertEqual(response.status_code, 404)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.DRAFT)

    def test_manager_decides_only_requests_in_own_org(self):
        request_obj = self.submit(self.make_request())
        self.client.force_login(self.manager_b)
        self.assertEqual(
            self.client.post(reverse('selfservice:decide', args=[request_obj.pk]), {'decision': 'approve'}).status_code,
            404,
        )
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.SUBMITTED)

        self.client.force_login(self.manager_a)
        response = self.client.post(reverse('selfservice:decide', args=[request_obj.pk]), {'decision': 'approve'})
        self.assertEqual(response.status_code, 302)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.APPROVED)

    def test_owner_withdraws_submitted_request_and_tasks_cancelled(self):
        request_obj = self.submit(self.make_request())
        self.assertEqual(Task.objects.for_entity('ServiceRequest', request_obj.pk).open().count(), 1)

        self.client.force_login(self.colleague)
        self.assertEqual(self.client.post(reverse('selfservice:withdraw', args=[request_obj.pk])).status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.post(reverse('selfservice:withdraw', args=[request_obj.pk]))
        self.assertEqual(response.status_code, 302)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.CANCELLED)
        self.assertEqual(Task.objects.for_entity('ServiceRequest', request_obj.pk).open().count(), 0)

    def test_cannot_withdraw_after_decision(self):
        request_obj = self.submit(self.make_request())
        self.client.force_login(self.manager_a)
        self.client.post(reverse('selfservice:decide', args=[request_obj.pk]), {'decision': 'approve'})

        self.client.force_login(self.owner)
        self.client.post(reverse('selfservice:withdraw', args=[request_obj.pk]))
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.APPROVED)

    def test_only_owner_can_close_approved_request(self):
        request_obj = self.submit(self.make_request())
        self.client.force_login(self.manager_a)
        self.client.post(reverse('selfservice:decide', args=[request_obj.pk]), {'decision': 'approve'})

        self.client.force_login(self.colleague)
        self.assertEqual(self.client.post(reverse('selfservice:close', args=[request_obj.pk])).status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.post(reverse('selfservice:close', args=[request_obj.pk]))
        self.assertEqual(response.status_code, 302)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, ServiceRequest.CLOSED)
