from django.core.management.base import BaseCommand, CommandError

from sap.client import SapClient


class Command(BaseCommand):
    help = 'فحص الاتصال بخدمة SAP (المحاكاة أو النظام الحقيقي) وطباعة ملخص البيانات.'

    def add_arguments(self, parser):
        parser.add_argument('--file-number', default='', help='رقم ملف لفحص الملف الموحّد للموظف')

    def handle(self, *args, **options):
        if hasattr(self.stdout, 'reconfigure'):
            self.stdout.reconfigure(encoding='utf-8')
        client = SapClient()
        health = client.health()
        if not health.ok:
            raise CommandError(health.error)

        data = health.data or {}
        counts = data.get('counts') or {}
        self.stdout.write(
            f"الحالة: {data.get('status')} · النظام: {data.get('system')} · الإصدار: {data.get('version')}"
        )
        self.stdout.write(
            f"وحدات: {counts.get('orgUnits')} · موظفون: {counts.get('employees')} · "
            f"وظائف: {counts.get('jobs')} · مدربون: {counts.get('trainers')} · "
            f"منسقون: {counts.get('coordinators')} · زمن الاستجابة: {health.elapsed_ms} م.ث"
        )

        file_number = (options.get('file_number') or '').strip()
        if file_number:
            profile = client.profile(file_number)
            if not profile.ok:
                raise CommandError(profile.error)
            employee = (profile.data or {}).get('employee') or {}
            unit = (profile.data or {}).get('orgUnit') or {}
            self.stdout.write(
                f"الملف: {employee.get('fileNumber')} · {employee.get('fullName')} · "
                f"{unit.get('name')} · {profile.elapsed_ms} م.ث"
            )
