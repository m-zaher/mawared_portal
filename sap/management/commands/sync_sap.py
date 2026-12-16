from django.core.management.base import BaseCommand, CommandError

from sap.client import SapClient
from sap.sync import (
    sync_coordinators, sync_employees, sync_jobs, sync_org_units, sync_trainers,
)

STEPS = (
    ('الوحدات التنظيمية', sync_org_units),
    ('الموظفون', sync_employees),
    ('المسميات الوظيفية', sync_jobs),
    ('المدربون', sync_trainers),
    ('منسقو التدريب', sync_coordinators),
)


class Command(BaseCommand):
    help = 'مزامنة الوحدات والموظفين والوظائف والمدربين والمنسقين من SAP إلى قاعدة البيانات.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--allow-failure', action='store_true',
            help='عدم إيقاف التشغيل عند تعذر الاتصال بـ SAP (يُطبع تحذير فقط).',
        )

    def handle(self, *args, **options):
        if hasattr(self.stdout, 'reconfigure'):
            self.stdout.reconfigure(encoding='utf-8')
        client = SapClient()
        failures = []
        for label, sync_fn in STEPS:
            result, log = sync_fn(client)
            if result.ok:
                self.stdout.write(
                    f'{label}: {log.received} مستلم · {log.created} جديد · {log.updated} محدث'
                )
            elif options['allow_failure']:
                self.stderr.write(self.style.WARNING(f'{label}: {result.error}'))
                failures.append(result.error)
            else:
                raise CommandError(f'{label}: {result.error}')
        if failures:
            self.stdout.write(self.style.WARNING('اكتملت المزامنة جزئيًا. راجع إعدادات SAP أو حالتها.'))
