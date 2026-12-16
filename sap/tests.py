"""اختبارات تكامل SAP: العميل يتحدث مع خدمة المحاكاة المستقلة عبر OData فعلي."""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from .client import ERROR_CREDENTIALS, ERROR_DISABLED, ERROR_EMPTY, SapClient, SapResult

SERVICE_PARENT = Path(__file__).resolve().parents[2]
SERVICE_AVAILABLE = (SERVICE_PARENT / 'sap_service' / 'server.py').is_file()
USER = 'portal-test'
PASSWORD = 'portal-secret'


class SapClientGuardTests(SimpleTestCase):
    def test_disabled_client_never_calls_network(self):
        client = SapClient(base_url='http://127.0.0.1:1', enabled=False)
        result = client.health()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, ERROR_DISABLED)

    def test_missing_credentials_are_rejected_before_calling(self):
        client = SapClient(base_url='http://127.0.0.1:1', username='', password='')
        result = client.employees()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, ERROR_CREDENTIALS)

    def test_empty_payload_is_rejected(self):
        client = SapClient(base_url='http://127.0.0.1:1', username='u', password='p')
        self.assertEqual(client.send_results([]).error, ERROR_EMPTY)
        self.assertEqual(client.send_results('   ').error, ERROR_EMPTY)
        self.assertEqual(client.send_results(None).error, ERROR_EMPTY)

    def test_unreachable_service_reports_connection_error(self):
        client = SapClient(base_url='http://127.0.0.1:1', username='u', password='p', timeout=2)
        result = client.health()
        self.assertFalse(result.ok)
        self.assertTrue('تعذر الاتصال' in result.error or 'مهلة الاتصال' in result.error, result.error)


@unittest.skipUnless(SERVICE_AVAILABLE, 'خدمة محاكاة SAP المستقلة غير موجودة بجوار المشروع')
class SapIntegrationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sys.path.insert(0, str(SERVICE_PARENT))
        from sap_service.config import Settings
        from sap_service.data import ResultStore
        from sap_service.server import SapServer, SapService

        cls._storage = tempfile.TemporaryDirectory()
        settings = Settings(host='127.0.0.1', port=0, client='100', username=USER,
                            password=PASSWORD, rate_limit=100_000, latency_ms=0)
        service = SapService(settings)
        service.results = ResultStore(Path(cls._storage.name))
        cls.server = SapServer(settings, service=service)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._storage.cleanup()
        super().tearDownClass()

    def sap_client(self, **options) -> SapClient:
        defaults = dict(base_url=self.base_url, username=USER, password=PASSWORD,
                        client='100', enabled=True, timeout=10)
        defaults.update(options)
        return SapClient(**defaults)

    def test_health(self):
        result = self.sap_client().health()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.data['status'], 'UP')
        self.assertGreater(result.data['counts']['employees'], 0)

    def test_metadata_returns_edmx(self):
        result = self.sap_client().metadata()
        self.assertTrue(result.ok, result.error)
        self.assertIn('<edmx:Edmx', result.data)

    def test_wrong_password_is_rejected(self):
        result = self.sap_client(password='wrong').employees()
        self.assertFalse(result.ok)
        self.assertEqual(result.status, 401)

    def test_wrong_sap_client_is_rejected(self):
        result = self.sap_client(client='999').employees()
        self.assertFalse(result.ok)
        self.assertEqual(result.status, 400)

    def test_employees_paging_and_normalisation(self):
        result = self.sap_client().employees(page=1, page_size=5)
        self.assertTrue(result.ok, result.error)
        data = result.data
        self.assertEqual(len(data['items']), 5)
        self.assertGreater(data['total'], 5)
        self.assertEqual(data['page'], 1)
        first = data['items'][0]
        self.assertIn('fileNumber', first)
        self.assertIn('fullName', first)
        self.assertNotIn('FileNumber', first)

    def test_employees_search(self):
        result = self.sap_client().employees(search='1000', page_size=50)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.data['items'])
        for item in result.data['items']:
            self.assertIn('1000', f"{item['fileNumber']} {item['fullName']} {item['jobTitle']}")

    def test_employee_and_profile(self):
        listing = self.sap_client().employees(page_size=1)
        file_number = listing.data['items'][0]['fileNumber']
        employee = self.sap_client().employee(file_number)
        self.assertTrue(employee.ok, employee.error)
        self.assertEqual(employee.data['fileNumber'], file_number)

        profile = self.sap_client().profile(file_number)
        self.assertTrue(profile.ok, profile.error)
        self.assertEqual(profile.data['employee']['fileNumber'], file_number)
        self.assertIn('orgUnit', profile.data)
        self.assertIn('qualifications', profile.data)
        self.assertIn('leaveBalances', profile.data)
        hire_date = profile.data['employee'].get('hireDate') or ''
        self.assertNotIn('/Date(', hire_date)

    def test_manager_chain(self):
        listing = self.sap_client().employees(page_size=50)
        with_manager = next(
            (item for item in listing.data['items'] if item.get('managerFileNumber')), None)
        self.assertIsNotNone(with_manager)
        result = self.sap_client().manager(with_manager['fileNumber'])
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.data['fileNumber'], with_manager['managerFileNumber'])

    def test_org_units_and_children(self):
        result = self.sap_client().org_units(page_size=500)
        self.assertTrue(result.ok, result.error)
        units = result.data['items']
        self.assertTrue(units)
        # بعض إحالات الآباء في بيانات SAP تشير لوحدات خارج التصدير — نختار أبًا موجودًا
        codes = {unit['code'].lstrip('0') for unit in units}
        parent = next((unit for unit in units
                       if unit.get('parentCode') and unit['parentCode'].lstrip('0') in codes), None)
        self.assertIsNotNone(parent)
        children = self.sap_client().org_unit_children(parent['parentCode'])
        self.assertTrue(children.ok, children.error)
        self.assertIsInstance(children.data['items'], list)

    def test_org_tree(self):
        result = self.sap_client().org_tree()
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.data)
        self.assertIn('code', result.data[0])

    def test_jobs(self):
        result = self.sap_client().jobs(page_size=10)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.data['items'])
        self.assertIn('title', result.data['items'][0])

    def test_trainers(self):
        result = self.sap_client().trainers(page_size=50)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.data['items'])
        trainer = result.data['items'][0]
        self.assertIn('fileNumber', trainer)
        self.assertIn('fullName', trainer)
        self.assertIn('jobTitle', trainer)
        self.assertIn('orgUnitName', trainer)
        self.assertNotIn('/Date(', trainer['accreditationDate'])

    def test_coordinators(self):
        result = self.sap_client().coordinators(active=True, page_size=50)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.data['items'])
        coordinator = result.data['items'][0]
        self.assertIn('coordinationType', coordinator)
        self.assertIn('orgUnitName', coordinator)

    def test_qualifications_and_leave_balances(self):
        listing = self.sap_client().employees(page_size=1)
        file_number = listing.data['items'][0]['fileNumber']
        qualifications = self.sap_client().qualifications(file_number)
        self.assertTrue(qualifications.ok, qualifications.error)
        balances = self.sap_client().leave_balances(file_number)
        self.assertTrue(balances.ok, balances.error)
        self.assertIsInstance(balances.data['items'], list)

    def test_send_results_with_csrf(self):
        client = self.sap_client()
        payload = [{'fileNumber': '1000', 'eventCode': 'EV-1', 'result': 'ناجح'}]
        result = client.send_results(payload)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.status, 201)
        self.assertEqual(result.data['d']['Records'], 1)
        again = client.send_results(payload)
        self.assertTrue(again.ok, again.error)

    def test_unknown_employee_returns_sap_error(self):
        result = self.sap_client().employee('NO-SUCH-FILE')
        self.assertFalse(result.ok)
        self.assertEqual(result.status, 404)
        self.assertIn('رفض SAP العملية', result.error)

class FakeClient:
    def __init__(self, items):
        self.items = items

    def jobs(self, **kwargs):
        return SapResult(ok=True, data={'items': self.items}, elapsed_ms=3)

    def trainers(self, **kwargs):
        return SapResult(ok=True, data={'items': self.items}, elapsed_ms=3)

    def coordinators(self, **kwargs):
        return SapResult(ok=True, data={'items': self.items}, elapsed_ms=3)


class SapSyncTests(TestCase):
    def test_jobs_are_upserted_without_duplicating_names(self):
        from training.models import JobTitle
        from .sync import sync_jobs

        JobTitle.objects.create(name='مدير عام التدريب')
        client = FakeClient([{'code': 'J-1000', 'title': 'مدير عام التدريب'}])
        result, log = sync_jobs(client)
        self.assertTrue(result.ok)
        self.assertEqual(log.received, 1)
        self.assertEqual(log.updated, 1)
        self.assertEqual(JobTitle.objects.filter(name='مدير عام التدريب').count(), 1)
        self.assertEqual(JobTitle.objects.get(name='مدير عام التدريب').sap_code, 'J-1000')

    def test_trainers_are_synced_from_sap_and_keep_local_links(self):
        from accounts.models import Employee
        from training.models import Trainer
        from .sync import sync_trainers

        Employee.objects.create(
            file_number='10001', full_name='موظف ساب', job_title='مدير عام التدريب',
            org_unit_code='TRN', org_unit_name='قطاع التدريب', phone='01000010001',
            email='10001@egyptpost.gov.eg')
        trainer = Trainer.objects.create(file_number='10001', full_name='اسم قديم')
        client = FakeClient([{
            'fileNumber': '10001', 'fullName': 'أحمد محمود السيد', 'jobTitle': 'مدير عام التدريب',
            'orgUnitCode': 'TRN', 'orgUnitName': 'قطاع التدريب', 'phone': '01000010001',
            'email': '10001@egyptpost.gov.eg', 'yearsExperience': 15,
            'qualifications': 'مؤهل عالٍ', 'accreditationDate': '2024-01-15T00:00:00Z',
            'accreditationExpiry': '2027-01-15T00:00:00Z', 'status': 'Accredited',
        }])
        result, log = sync_trainers(client)
        self.assertTrue(result.ok)
        # تحديث واحد من نقطة Trainers + واحد من مزامنة الهوية مع سجل الموظف
        self.assertEqual((log.created, log.updated), (0, 2))
        trainer.refresh_from_db()
        # الهوية تأتي من سجل الموظف في SAP لا من نقطة Trainers
        self.assertEqual(trainer.full_name, 'موظف ساب')
        self.assertEqual(trainer.org_unit_name, 'قطاع التدريب')
        self.assertEqual(trainer.qualifications, 'مؤهل عالٍ')
        self.assertEqual(trainer.accreditation_expiry.isoformat(), '2027-01-15')
        self.assertIsNotNone(trainer.sap_synced_at)

    def test_coordinators_are_synced_from_sap(self):
        from accounts.models import Employee
        from training.models import Coordinator
        from .sync import sync_coordinators

        Employee.objects.create(file_number='10008', full_name='موظف ساب',
                                job_title='مسئول تدريب')
        client = FakeClient([{
            'fileNumber': '10008', 'fullName': 'ياسمين حسام الدين', 'jobTitle': 'مسئول تدريب',
            'orgUnitCode': 'TRN', 'orgUnitName': 'قطاع التدريب', 'phone': '',
            'email': '', 'coordinationType': 'Internal', 'startDate': '2026-01-01T00:00:00Z',
            'endDate': '2026-12-31T00:00:00Z', 'isActive': True,
        }])
        result, log = sync_coordinators(client)
        self.assertTrue(result.ok)
        self.assertEqual(log.created, 1)
        coordinator = Coordinator.objects.get(file_number='10008')
        self.assertEqual(coordinator.job_title, 'مسئول تدريب')
        self.assertEqual(coordinator.coordination_type, 'Internal')
        self.assertTrue(coordinator.is_active)
        self.assertIsNotNone(coordinator.sap_synced_at)

    def test_trainers_and_coordinators_without_sap_employee_are_skipped(self):
        from training.models import Coordinator, Trainer
        from .sync import sync_coordinators, sync_trainers

        # SAP قد تُرجع مدربين/منسقين بملفات لا وجود لها في سجل الموظفين — تُتخطى
        result, _ = sync_trainers(FakeClient([{'fileNumber': '99999'}]))
        self.assertTrue(result.ok)
        self.assertFalse(Trainer.objects.filter(file_number='99999').exists())
        result, _ = sync_coordinators(FakeClient([{'fileNumber': '99999'}]))
        self.assertTrue(result.ok)
        self.assertFalse(Coordinator.objects.filter(file_number='99999').exists())

        # والسجلات المحلية اليتيمة تُعلَّم غير نشطة
        Trainer.objects.create(file_number='88888', full_name='مدرب وهمي')
        Coordinator.objects.create(file_number='88888', full_name='منسق وهمي')
        sync_trainers(FakeClient([]))
        sync_coordinators(FakeClient([]))
        self.assertEqual(Trainer.objects.get(file_number='88888').status, 'Inactive')
        self.assertFalse(Coordinator.objects.get(file_number='88888').is_active)

    def test_employee_form_fills_identity_from_sap_cache(self):
        from accounts.models import Employee
        from training.forms import build_employee_form
        from training.models import Trainer
        from training.resources import RESOURCES

        Employee.objects.create(file_number='10003', full_name='خالد فؤاد حسن',
                                job_title='مدير إدارة التدريب', org_unit_code='TRN',
                                org_unit_name='قطاع التدريب', phone='01000010003',
                                email='10003@egyptpost.gov.eg')
        form_class = build_employee_form(RESOURCES['trainers'])
        form = form_class(data={
            'file_number': '10003', 'years_experience': 12, 'qualifications': '',
            'accreditation_date': '2024-01-15', 'accreditation_expiry': '2027-01-15',
            'status': 'Accredited',
        })
        self.assertTrue(form.is_valid(), form.errors)
        trainer = form.save()
        self.assertEqual(trainer.full_name, 'خالد فؤاد حسن')
        self.assertEqual(trainer.job_title, 'مدير إدارة التدريب')
        self.assertEqual(trainer.org_unit_name, 'قطاع التدريب')
        self.assertTrue(Trainer.objects.filter(file_number='10003').exists())
