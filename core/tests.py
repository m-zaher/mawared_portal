import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from reportlab.pdfbase import pdfmetrics

from accounts.models import OrgUnit, Role, User
from accounts.permissions import Caps
from core.pdf import FONT_REGULAR, ar
from selfservice.models import RequestType, ServiceRequest

from .models import AuditLog


class SeedCommandTests(TestCase):
    def test_empty_database_then_repeat_with_directory(self):
        from io import StringIO
        from django.core.management import call_command
        from accounts.models import Employee
        from training.models import TrainingEvent, TrainingPlanItem

        call_command('seed', stdout=StringIO())
        admin = User.objects.get(username='admin')
        self.assertTrue(admin.is_superuser)
        self.assertEqual(TrainingPlanItem.objects.count(), 3)
        for item in TrainingPlanItem.objects.all():
            self.assertEqual((item.source_type, item.target_count, item.groups_count),
                             ('CentralInitiative', 25, 1))
        self.assertFalse(TrainingEvent.objects.exists())
        unit = OrgUnit.objects.create(code='DEMO', name='وحدة اختبار')
        Employee.objects.create(file_number='90001', full_name='موظف تجريبي',
                                org_unit_code=unit.code, job_title='مدرب')
        admin.set_unusable_password()
        admin.save(update_fields=['password'])
        for _ in range(2):
            call_command('seed', stdout=StringIO())
        admin.refresh_from_db()
        self.assertFalse(admin.has_usable_password())
        self.assertEqual(TrainingPlanItem.objects.count(), 3)
        event = TrainingEvent.objects.get()
        self.assertEqual(event.plan_item.program_id, event.program_id)
        self.assertEqual(event.plan_item.allocation_usage(), (25, 1))
        group = event.groups.get()
        allocation = group.unit_allocations.get()
        self.assertEqual(allocation.allocated_count, group.capacity)
        self.assertEqual(allocation.target_unit.required_count, group.capacity)
        self.assertEqual(allocation.target_unit.nomination_requests.get().requested_count, group.capacity)
        self.assertEqual(event.nominations.count(), 1)


class NotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user('notification-owner', make_role('NotificationUser', [Caps.PORTAL, Caps.TASK_VIEW]))
        cls.other = make_user('notification-other', None)

    def setUp(self):
        from .models import Notification
        self.Notification = Notification
        self.client.force_login(self.user)
        self.row = Notification.objects.create(user=self.user, title='Notification test', url='/notifications/')

    def action(self, name, row=None, **data):
        return self.client.post(reverse('core:' + name, args=[(row or self.row).pk]), data,
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_read_unread_archive_restore_and_counts(self):
        self.assertEqual(self.action('notification_read', action='read').json()['unread'], 0)
        self.assertEqual(self.action('notification_read', action='unread').json()['unread'], 1)
        self.assertEqual(self.action('notification_archive').json()['unread'], 0)
        self.row.refresh_from_db()
        self.assertIsNone(self.row.read_at)
        self.assertIsNone(self.row.completed_at)
        self.assertEqual(self.action('notification_restore').json()['unread'], 1)

    def test_owner_post_and_csrf_are_required(self):
        from django.test import Client
        other = self.Notification.objects.create(user=self.other, title='Private')
        for name in ['notification_read', 'notification_archive', 'notification_restore']:
            self.assertEqual(self.action(name, other).status_code, 404)
            self.assertEqual(self.client.get(reverse('core:' + name, args=[self.row.pk])).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(reverse('core:notification_read', args=[self.row.pk])).status_code, 403)

    def test_open_marks_read_and_blocks_external_redirect(self):
        self.row.url = 'https://example.org/unsafe'
        self.row.save(update_fields=['url'])
        response = self.action('notification_read')
        self.assertRedirects(response, reverse('core:notifications'), fetch_redirect_response=False)
        self.row.refresh_from_db()
        self.assertIsNotNone(self.row.read_at)

    def test_read_all_excludes_archived_external_failed_and_other_users(self):
        from django.utils import timezone
        rows = [self.Notification.objects.create(user=self.user, title='Excluded', **values) for values in
                [{'archived_at': timezone.now()}, {'channel': 'Email'}, {'status': 'Failed'}]]
        rows.append(self.Notification.objects.create(user=self.other, title='Private'))
        self.client.post(reverse('core:notifications_read_all'))
        for row in rows:
            row.refresh_from_db()
            self.assertIsNone(row.read_at)
        self.row.refresh_from_db()
        self.assertIsNotNone(self.row.read_at)

    def test_list_feed_filtering_and_task_separation(self):
        from workflow.models import Task
        from django.utils import timezone
        self.Notification.objects.create(user=self.user, title='Hidden external', channel='Email')
        self.Notification.objects.create(user=self.user, title='Hidden archive', archived_at=timezone.now())
        task = Task.objects.create(title='Distinct task title', assignee=self.user)
        response = self.client.get(reverse('core:notifications'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['unread_notifications'], 1)
        self.assertEqual(list(response.context['notifications']), [self.row])
        response = self.client.get(reverse('core:notification_feed'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertContains(response, self.row.title, count=1)
        self.assertContains(response, task.title, count=1)
        self.assertNotContains(response, 'Hidden external')
        self.assertContains(response, f'?task={task.pk}')
        response = self.client.get(reverse('core:notifications'), {'state': 'read', 'from': '2026-99-99'})
        self.assertEqual(list(response.context['notifications']), [])
        self.assertEqual(self.client.get(reverse('core:notifications'), {'q': 'missing'}).context['paginator'].count, 0)

    def test_aggregate_realerts_updates_metadata_and_completion_creates_new_row(self):
        from .services import notify, complete_notifications
        from django.utils import timezone
        first = notify(self.user, 'First', category='Action', aggregate_key='test', subject_type='Test', subject_id=7)
        first.read_at = timezone.now()
        first.save(update_fields=['read_at'])
        second = notify(self.user, 'Updated', category='Action', aggregate_key='test',
                        subject_type='Test', subject_id=7, required_action='New action', module='training')
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.occurrences, 2)
        self.assertIsNone(second.read_at)
        self.assertEqual(second.required_action, 'New action')
        self.assertEqual(self.Notification.objects.inbox(self.user).recent().first(), second)
        complete_notifications('Test', 7)
        third = notify(self.user, 'Next stage', category='Action', aggregate_key='test', subject_type='Test', subject_id=7)
        self.assertNotEqual(second.pk, third.pk)

    def test_template_and_delivery_are_bounded_and_do_not_resend_success(self):
        from .models import NotificationTemplate
        from .services import notify
        from .delivery import deliver, MAX_ATTEMPTS
        NotificationTemplate.objects.create(code='test-email', name='Test', channel='Email',
                                            subject='Hello {{ name }}', body='Message {{ name }}')
        self.user.email = 'owner@example.org'
        self.user.save(update_fields=['email'])
        row = notify(self.user, '', template_code='test-email', context={'name': 'Owner'})
        self.assertEqual(row.title, 'Hello Owner')
        self.assertEqual(row.status, 'Pending')
        with patch('core.delivery.send_mail') as send:
            self.assertTrue(deliver(row))
            self.assertTrue(deliver(row))
            self.assertEqual(send.call_count, 1)
        failed = self.Notification.objects.create(user=self.user, title='Fail', channel='Email', status='Pending')
        with patch('core.delivery.send_mail', side_effect=RuntimeError('Unavailable')) as send:
            for _ in range(MAX_ATTEMPTS + 1):
                self.assertFalse(deliver(failed))
            self.assertEqual(send.call_count, MAX_ATTEMPTS)
        failed.refresh_from_db()
        self.assertEqual(failed.attempts, MAX_ATTEMPTS)

    def test_task_completion_closes_action_but_does_not_mark_it_read(self):
        from .services import notify
        from workflow.models import Task
        task = Task.objects.create(title='Do work', assignee=self.user)
        row = notify(self.user, 'Task', category='Action', subject_type='Task', subject_id=task.pk)
        self.client.post(reverse('workflow:complete', args=[task.pk]))
        row.refresh_from_db()
        self.assertIsNotNone(row.completed_at)
        self.assertIsNone(row.read_at)

    def test_bulk_archive_preserves_open_actions_and_requires_admin(self):
        from django.utils import timezone
        from datetime import timedelta
        old = timezone.now() - timedelta(days=40)
        self.row.read_at = old
        self.row.save(update_fields=['read_at'])
        action = self.Notification.objects.create(user=self.user, title='Still pending', category='Action', read_at=old)
        url = reverse('core:notifications_archive_stale')
        self.assertEqual(self.client.post(url).status_code, 403)
        admin = make_user('notification-admin', make_role('NotificationAdmin', [Caps.PORTAL, Caps.ADMIN], modules=('portal', 'system-admin')))
        self.client.force_login(admin)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.row.refresh_from_db()
        action.refresh_from_db()
        self.assertIsNotNone(self.row.archived_at)
        self.assertIsNone(action.archived_at)

    def test_task_link_is_scoped_and_bulk_close_completes_notifications(self):
        from workflow.models import Task
        from workflow.services import close_for_entity
        from .services import notify
        mine = Task.objects.create(title='Mine', assignee=self.user, entity_type='Test', entity_id='9')
        other = Task.objects.create(title='Other private task', assignee=self.other)
        row = notify(self.user, 'Do it', category='Action', subject_type='Task', subject_id=mine.pk)
        response = self.client.get(reverse('workflow:my_tasks'), {'task': other.pk})
        self.assertNotContains(response, other.title)
        response = self.client.get(reverse('workflow:my_tasks'), {'task': mine.pk})
        self.assertContains(response, mine.title)
        close_for_entity('Test', 9)
        row.refresh_from_db()
        self.assertIsNotNone(row.completed_at)

    def test_legacy_placeholders_and_warning_are_not_open_actions(self):
        from .models import NotificationTemplate
        from .services import notify
        NotificationTemplate.objects.create(code='legacy-test', name='Legacy', subject='Hello {name}', body='{{ name }}')
        row = notify(self.user, '', template_code='legacy-test', context={'name': '<Owner>'}, category='Warning')
        self.assertEqual(row.title, 'Hello <Owner>')
        self.assertEqual(row.body, '<Owner>')
        self.assertEqual(row.category, 'System')
        self.assertEqual(self.client.get(reverse('core:notifications'), {'pending': '1'}).context['paginator'].count, 0)
        self.assertContains(self.client.get(reverse('core:notifications')), 'Hello &lt;Owner&gt;')

    def test_invalid_optional_template_does_not_abort_business_notification(self):
        from .models import NotificationTemplate
        from .services import notify
        NotificationTemplate.objects.create(code='invalid-template', name='Invalid', subject='{missing}', body='Message')
        with self.assertLogs('core.services', level='WARNING'):
            row = notify(self.user, 'Fallback title', body='Fallback body', template_code='invalid-template')
        self.assertEqual(row.title, 'Fallback title')
        self.assertEqual(row.body, 'Fallback body')
        self.assertEqual(row.status, 'Sent')

    def test_bell_hides_tasks_without_permission(self):
        viewer = make_user('notification-viewer', make_role('NotificationViewer', [Caps.PORTAL]))
        self.client.force_login(viewer)
        response = self.client.get(reverse('core:notification_feed'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="nc-tasks"')
        self.assertNotContains(response, reverse('workflow:my_tasks'))


class DatabaseEnvironmentTests(SimpleTestCase):
    settings_file = Path(__file__).resolve().parents[1] / 'config' / 'settings.py'

    def load_settings(self, values, inherited=None, shared=''):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            portal = root / 'mawared_portal'
            config = portal / 'config'
            config.mkdir(parents=True)
            (root / '.env').write_text(shared, encoding='utf-8')
            (portal / '.env').write_text('DJANGO_SECRET_KEY=test-only\n' + values, encoding='utf-8')
            settings_file = config / 'settings.py'
            settings_file.write_bytes(self.settings_file.read_bytes())
            with patch.dict(os.environ, inherited or {}, clear=True):
                return runpy.run_path(str(settings_file))['DATABASES']['default']

    def test_process_overrides_local_and_shared_settings_fill_gaps(self):
        database = self.load_settings(
            'DB_HOST=local\nDB_NAME=LocalDB\n', inherited={'DB_HOST': 'process'},
            shared='DB_HOST=shared\nDB_NAME=SharedDB\nDB_USER=shared_user\n')
        self.assertEqual(database['HOST'], 'process')
        self.assertEqual(database['NAME'], 'LocalDB')
        self.assertEqual(database['USER'], 'shared_user')

    def test_sql_server_is_the_only_engine(self):
        database = self.load_settings('DB_HOST=sql.example\nDB_NAME=Portal\nDB_USER=sa\n')
        self.assertEqual(database['ENGINE'], 'mssql')
        self.assertEqual(database['HOST'], 'sql.example')
        self.assertEqual(database['NAME'], 'Portal')

    def test_mssql_options_are_read_from_environment(self):
        database = self.load_settings(
            'DB_HOST=sql.example\nDB_NAME=Portal\nDB_USER=sa\n'
            'MSSQL_DRIVER=ODBC Driver 18 for SQL Server\n'
            'MSSQL_EXTRA_PARAMS=Encrypt=yes;TrustServerCertificate=no\n'
            'DB_CONNECTION_TIMEOUT=7\nDB_QUERY_TIMEOUT=42\nDB_CONN_MAX_AGE=30\n',
        )
        self.assertEqual(database['ENGINE'], 'mssql')
        self.assertEqual(database['HOST'], 'sql.example')
        self.assertEqual(database['NAME'], 'Portal')
        self.assertEqual(database['OPTIONS']['driver'], 'ODBC Driver 18 for SQL Server')
        self.assertEqual(database['OPTIONS']['extra_params'], 'Encrypt=yes;TrustServerCertificate=no')
        self.assertEqual(database['OPTIONS']['connection_timeout'], 7)
        self.assertEqual(database['OPTIONS']['query_timeout'], 42)
        self.assertEqual(database['CONN_MAX_AGE'], 30)

    def test_sqlite_engine_is_never_configured(self):
        database = self.load_settings('DB_ENGINE=sqlite\nSQLITE_NAME=data/local.sqlite3\n')
        self.assertEqual(database['ENGINE'], 'mssql')
        self.assertNotIn('sqlite', str(database).lower())


def make_role(code, capabilities, scope=Role.SCOPE_ORG, modules=('portal',)):
    return Role.objects.create(
        code=code, name=code, scope=scope,
        capabilities=list(capabilities), modules=list(modules),
    )


def make_user(username, role, org=None):
    user = User.objects.create_user(username=username, password='Str0ngPass!2026', org_unit=org)
    if role is not None:
        user.roles.add(role)
    return user


class RequestPdfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = OrgUnit.objects.create(code='A', name='إدارة أ')
        cls.org_b = OrgUnit.objects.create(code='B', name='إدارة ب')
        employee = make_role('Employee', [Caps.PORTAL, Caps.REQUEST_SUBMIT])
        manager = make_role('Manager', [Caps.PORTAL, Caps.REQUEST_MANAGE])
        cls.owner = make_user('owner', employee, cls.org_a)
        cls.manager_same_org = make_user('manager-a', manager, cls.org_a)
        cls.manager_other_org = make_user('manager-b', manager, cls.org_b)
        cls.outsider = make_user('outsider', make_role('Viewer', [Caps.PORTAL]), cls.org_b)
        request_type = RequestType.objects.create(
            code='leave', name='طلب إجازة', approver_role='Manager', sla_days=3,
        )
        cls.request = ServiceRequest.objects.create(
            requester=cls.owner, request_type=request_type,
            subject='إجازة اعتيادية', details='خمسة أيام اعتبارًا من 10 نوفمبر.',
        )

    def pdf_url(self):
        return reverse('selfservice:pdf', args=[self.request.pk])

    def test_owner_receives_pdf_and_print_is_audited(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.pdf_url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('inline', response['Content-Disposition'])
        self.assertIn("filename*=UTF-8''", response['Content-Disposition'])
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertTrue(AuditLog.objects.filter(action='RequestPrinted', entity='ServiceRequest').exists())

    def test_same_org_manager_can_print_request(self):
        self.client.force_login(self.manager_same_org)
        self.assertEqual(self.client.get(self.pdf_url()).status_code, 200)

    def test_detail_page_exposes_pdf_action(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('selfservice:detail', args=[self.request.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.pdf_url())

    def test_other_org_manager_cannot_print_request(self):
        self.client.force_login(self.manager_other_org)
        self.assertEqual(self.client.get(self.pdf_url()).status_code, 403)

    def test_unrelated_employee_cannot_print_request(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.pdf_url()).status_code, 403)

    def test_detail_and_pdf_require_portal_module(self):
        broken = make_user('broken', make_role('Broken', [Caps.PORTAL], modules=[]))
        self.client.force_login(broken)
        self.assertEqual(self.client.get(reverse('selfservice:detail', args=[self.request.pk])).status_code, 403)
        self.assertEqual(self.client.get(self.pdf_url()).status_code, 403)


class AuditExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.auditor = make_user(
            'auditor', make_role(
                'Auditor', [Caps.PORTAL, Caps.AUDIT_VIEW], Role.SCOPE_GLOBAL,
                modules=('portal', 'system-admin'),
            ),
        )
        cls.member = make_user('member', make_role('Member', [Caps.PORTAL]))
        AuditLog.objects.create(username='owner', action='Login', entity='User')
        AuditLog.objects.create(username='owner', action='RequestPrinted', entity='ServiceRequest')

    def test_audit_export_requires_capability(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('core:audit'), {'export': 'pdf'}).status_code, 403)

    def test_audit_export_returns_filtered_pdf(self):
        self.client.force_login(self.auditor)
        response = self.client.get(reverse('core:audit'), {'export': 'pdf', 'f_action': 'Login'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertTrue(AuditLog.objects.filter(action='AuditLogExported').exists())

    def test_audit_export_csv_has_bom_and_header(self):
        self.client.force_login(self.auditor)
        response = self.client.get(reverse('core:audit'), {'export': 'csv'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'\xef\xbb\xbf'))
        self.assertIn('attachment', response['Content-Disposition'])

    def test_audit_export_xlsx(self):
        self.client.force_login(self.auditor)
        response = self.client.get(reverse('core:audit'), {'export': 'xlsx'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'PK'))
        self.assertIn('spreadsheetml', response['Content-Type'])

    def test_audit_column_filter_narrows_rows(self):
        self.client.force_login(self.auditor)
        response = self.client.get(reverse('core:audit'), {'f_action': 'Login'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_obj'].paginator.count, 1)

    def test_audit_page_exposes_export_actions(self):
        self.client.force_login(self.auditor)
        response = self.client.get(reverse('core:audit'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'export=pdf')
        self.assertContains(response, 'export=xlsx')
        self.assertContains(response, 'export=csv')


class IntegrationSyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role = make_role(
            'Integrator', [Caps.PORTAL, Caps.INTEGRATION], Role.SCOPE_GLOBAL,
            modules=('portal', 'system-admin'),
        )
        cls.user = make_user('integrator', role)

    def test_sync_all_reports_aggregated_counts(self):
        from types import SimpleNamespace

        calls = []

        def fake_sync(entity):
            def run(client, actor=None, request=None):
                calls.append(entity)
                result = SimpleNamespace(ok=True, error='')
                log = SimpleNamespace(received=2, created=1, updated=1)
                return result, log
            return run

        self.client.force_login(self.user)
        with patch('sap.sync.sync_org_units', fake_sync('org')), \
                patch('sap.sync.sync_employees', fake_sync('employees')), \
                patch('sap.sync.sync_jobs', fake_sync('jobs')), \
                patch('sap.sync.sync_trainers', fake_sync('trainers')), \
                patch('sap.sync.sync_coordinators', fake_sync('coordinators')):
            response = self.client.post(reverse('core:integration'), {'action': 'sync-all'})
        self.assertRedirects(response, reverse('core:integration'))
        self.assertEqual(calls, ['org', 'employees', 'jobs', 'trainers', 'coordinators'])
        messages = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(any('10' in message for message in messages), messages)

    def test_unknown_action_is_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('core:integration'), {'action': 'drop-everything'})
        self.assertRedirects(response, reverse('core:integration'))


class NoBrowserPrintTests(TestCase):
    def test_portal_templates_and_scripts_never_call_browser_print(self):
        roots = [settings.BASE_DIR / 'templates', settings.BASE_DIR / 'static']
        suffixes = {'.html', '.js', '.css', '.svg'}
        for root in roots:
            for path in root.rglob('*'):
                if path.suffix in suffixes and path.is_file():
                    content = path.read_text(encoding='utf-8', errors='ignore')
                    self.assertNotIn('window.print', content, f'{path} يستخدم الطباعة من المتصفح')


class PdfShapingTests(TestCase):
    def test_shaped_arabic_has_glyphs_in_embedded_font(self):
        font = pdfmetrics.getFont(FONT_REGULAR)
        sample = 'الإجراء اعتماد قطاع سجل الموارد البشرية طلب إجازة اعتيادية'
        missing = [char for char in ar(sample) if not font.face.charToGlyph.get(ord(char))]
        self.assertFalse(missing, f'حروف بلا رسم في الخط: {missing}')
