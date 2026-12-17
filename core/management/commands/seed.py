from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Employee, OrgUnit, Role, User
from accounts.permissions import ROLES
from core.models import (
    Announcement, City, Governorate, NotificationTemplate, PostalRegion, ReferenceItem, SystemSetting,
)
from selfservice.models import RequestType
from training.models import (
    CenterEquipment, Coordinator, EquipmentType, EventGroup, EventTargetUnit, GroupCoordinator,
    GroupTargetAllocation, GroupTrainer, Hall, JobTitle, NameOf, NeedsSurveyCycle, NeedsSurveyRequest, NeedsSurveyUnit, Nomination, NominationRequest,
    Statuses, Trainer, TrainingCategory, TrainingCenter, TrainingEvent, TrainingNeed, TrainingPlan,
    PlanItemInitiativeSettings, TrainingPlanItem, TrainingProgram,
)

REQUEST_TYPES = [
    {'code': 'annual-leave', 'name': 'طلب إجازة اعتيادية',
     'description': 'تقديم طلب إجازة اعتيادية ومتابعة اعتماده.', 'icon': 'calendar',
     'approver_role': 'HrOfficer', 'sla_days': 3},
    {'code': 'sick-leave', 'name': 'طلب إجازة مرضية',
     'description': 'تسجيل إجازة مرضية ومراجعة المستندات.', 'icon': 'calendar',
     'approver_role': 'HrOfficer', 'sla_days': 2},
    {'code': 'salary-certificate', 'name': 'شهادة راتب',
     'description': 'طلب شهادة راتب موجهة لجهة محددة.', 'icon': 'file',
     'approver_role': 'HrOfficer', 'sla_days': 5},
    {'code': 'hr-letter', 'name': 'خطاب موارد بشرية',
     'description': 'طلب خطاب رسمي من قطاع الموارد البشرية.', 'icon': 'mail',
     'approver_role': 'HrOfficer', 'sla_days': 5},
]

SETTINGS = [
    ('training.default_min_attendance', '80', 'int', 'Training', 'الحد الأدنى لنسبة الحضور %'),
    ('training.default_pass_score', '60', 'int', 'Training', 'درجة النجاح الافتراضية'),
    ('training.nomination_days', '10', 'int', 'Training', 'مدة فتح الترشيحات (أيام)'),
    ('training.reminder_days', '3', 'int', 'Training', 'التذكير قبل انتهاء الترشيح (أيام)'),
    ('training.apology_deadline_days', '1', 'int', 'Training', 'آخر موعد للاعتذار قبل بدء المجموعة (أيام)'),
    ('training.max_cost_without_approval', '50000', 'int', 'Training', 'حد التكلفة الذي يستلزم اعتمادًا إضافيًا'),
    ('training.max_upload_mb', '10', 'int', 'Training', 'أقصى حجم للملف المرفق (ميجابايت)'),
    ('security.login_max_attempts', '5', 'int', 'Security', 'عدد محاولات الدخول قبل الإيقاف المؤقت'),
]

NOTIFICATION_TEMPLATES = [
    ('EVENT_OPEN_NOMINATION', 'فتح الترشيحات', 'Portal',
     'فتح الترشيحات: {event_name}',
     'تم فتح الترشيحات لحدث {event_name}. الحصة المخصصة لوحدتكم {count} مقعد، وآخر موعد {deadline}.',
     '{event_name}, {count}, {deadline}'),
    ('NOMINATION_CONFIRMED', 'تأكيد الترشيح', 'Portal',
     'تم ترشيحك: {event_name}',
     'تم ترشيحك لحدث {event_name} في مجموعة {group_name} بتاريخ {start_date}.',
     '{event_name}, {group_name}, {start_date}'),
    ('RESULT_APPROVED', 'اعتماد النتيجة', 'Portal',
     'نتيجة تدريب: {program_name}',
     'تم اعتماد نتيجة تدريبك في {program_name}: {status} بنسبة حضور {attendance}%.',
     '{program_name}, {status}, {attendance}'),
    ('CERTIFICATE_ISSUED', 'إصدار شهادة', 'Portal',
     'شهادة تدريب: {program_name}',
     'تم إصدار شهادتك في {program_name}. رقم الشهادة {certificate_code}.',
     '{program_name}, {certificate_code}'),
    ('NEED_RETURNED', 'إرجاع احتياج', 'Portal',
     'احتياج بحاجة إلى استكمال: {need_title}',
     'أُعيد الاحتياج {need_title} للاستكمال. السبب: {reason}.',
     '{need_title}, {reason}'),
]

REFERENCE_ITEMS = {
    'NeedSource': [
        ('Plan', 'الخطة التدريبية'), ('JobAnalysis', 'تحليل الوظائف'), ('Performance', 'تقييم الأداء'),
        ('Management', 'طلب إداري'), ('Compliance', 'متطلبات رقابية'), ('Technology', 'تحديث تقني'),
        ('Other', 'أخرى'),
    ],
}

GOVERNORATES = [
    ('CAI', 'القاهرة'), ('GIZ', 'الجيزة'), ('ALX', 'الإسكندرية'), ('QAL', 'القليوبية'),
    ('SHR', 'الشرقية'), ('DKH', 'الدقهلية'), ('GHR', 'الغربية'), ('MNF', 'المنوفية'),
    ('BEH', 'البحيرة'), ('KFS', 'كفر الشيخ'), ('DMT', 'دمياط'), ('PSD', 'بورسعيد'),
    ('ISM', 'الإسماعيلية'), ('SUZ', 'السويس'), ('NSN', 'شمال سيناء'), ('SSN', 'جنوب سيناء'),
    ('FYM', 'الفيوم'), ('BNS', 'بني سويف'), ('MNY', 'المنيا'), ('ASY', 'أسيوط'),
    ('SOH', 'سوهاج'), ('QNA', 'قنا'), ('LXR', 'الأقصر'), ('ASW', 'أسوان'),
    ('RSA', 'البحر الأحمر'), ('WAD', 'الوادي الجديد'), ('MTG', 'مطروح'),
]

CITIES = {
    'CAI': ['مدينة نصر', 'المعادي', 'مصر الجديدة', 'حلوان', 'شبرا'],
    'GIZ': ['الدقي', 'المهندسين', '6 أكتوبر', 'الشيخ زايد', 'الهرم'],
    'ALX': ['سيدي جابر', 'العجمي', 'المنتزه', 'محرم بك'],
}

CATEGORIES = [
    ('إداري', 'برامج الإدارة والتخطيط والقيادة.'),
    ('حاسب آلي', 'برامج تقنية المعلومات والحاسب.'),
    ('مالي', 'برامج المحاسبة والمالية.'),
    ('فني', 'برامج التشغيل والصيانة الفنية.'),
    ('قانوني', 'برامج الشئون القانونية والعقود.'),
    ('قيادي', 'برامج إعداد القيادات.'),
    ('خدمة عملاء', 'برامج خدمة العملاء والجودة.'),
]

EQUIPMENT = [
    ('جهاز كمبيوتر', 'Device'), ('بروجيكتور', 'Device'), ('شاشة ذكية', 'Screen'),
    ('سبورة', 'Piece'), ('ميكروفون', 'Device'), ('سماعات', 'Set'), ('طابعة', 'Device'),
]

PROGRAMS = [
    ('الإدارة الإشرافية الفعالة', 'إداري', 'AttendanceAndExam', 5, 25, 70, 80),
    ('مهارات خدمة العملاء', 'خدمة عملاء', 'Attendance', 2, 10, None, 80),
    ('أساسيات الأمن السيبراني', 'حاسب آلي', 'AttendanceAndExam', 4, 20, 65, 80),
    ('إعداد القيادات الوسطى', 'قيادي', 'AttendanceAndExam', 6, 30, 70, 85),
    ('المحاسبة الحكومية', 'مالي', 'Exam', 3, 15, 60, 0),
]

ANNOUNCEMENTS = [
    ('REC-2026-01', 'أخصائي موارد بشرية', 'قطاع الموارد البشرية', 'الدرجة الثالثة'),
    ('REC-2026-02', 'منسق تدريب', 'قطاع التدريب', 'الدرجة الثانية'),
]


class Command(BaseCommand):
    help = 'تهيئة الأدوار والوحدات والتطبيقات والإعدادات والبيانات الأساسية وحساب مدير النظام.'

    @transaction.atomic
    def handle(self, *args, **options):
        self._seed_roles()
        self._seed_settings()
        self._seed_reference()
        self._seed_geography()
        self._seed_catalog()
        self._seed_training()
        self._seed_admin()

        self.stdout.write(self.style.SUCCESS(
            f'تمت التهيئة: {User.objects.count()} مستخدم، {Role.objects.count()} دور، '
            f'{OrgUnit.objects.count()} وحدة، {Employee.objects.count()} موظف، '
            f'{TrainingProgram.objects.count()} برنامج، {TrainingEvent.objects.count()} حدث.'
        ))

    def _seed_roles(self):
        for definition in ROLES:
            Role.objects.update_or_create(
                code=definition['code'],
                defaults={
                    'name': definition['name'],
                    'description': definition['description'],
                    'scope': definition['scope'],
                    'capabilities': definition['capabilities'],
                    'modules': definition['modules'],
                    'is_system': True,
                },
            )

    def _seed_settings(self):
        for key, value, value_type, group, label in SETTINGS:
            SystemSetting.objects.update_or_create(
                key=key,
                defaults={'value': value, 'value_type': value_type, 'group': group, 'label': label},
            )
        for code, name, channel, subject, body, variables in NOTIFICATION_TEMPLATES:
            NotificationTemplate.objects.update_or_create(
                code=code,
                defaults={'name': name, 'channel': channel, 'subject': subject, 'body': body,
                          'variables': variables, 'is_active': True},
            )

    def _seed_reference(self):
        for set_name, items in REFERENCE_ITEMS.items():
            for index, (code, name) in enumerate(items):
                ReferenceItem.objects.update_or_create(
                    set=set_name, code=code, defaults={'name': name, 'sort_order': index, 'is_active': True},
                )

    def _seed_geography(self):
        for code, name in GOVERNORATES:
            Governorate.objects.update_or_create(code=code, defaults={'name': name})
        for index, region_name in enumerate(['القاهرة', 'الإسكندرية', 'الدلتا', 'الصعيد', 'القناة'], start=1):
            PostalRegion.objects.get_or_create(name=region_name, defaults={'code': f'PR-{index:02d}'})
        for gov_code, names in CITIES.items():
            governorate = Governorate.objects.get(code=gov_code)
            for name in names:
                City.objects.get_or_create(governorate=governorate, name=name)

    def _seed_catalog(self):
        for name, description in CATEGORIES:
            TrainingCategory.objects.get_or_create(name=name, parent=None, defaults={'description': description})
        for name, unit in EQUIPMENT:
            EquipmentType.objects.get_or_create(name=name, defaults={'unit': unit})
        job_titles = sorted({
            employee.job_title for employee in Employee.objects.exclude(job_title='')[:200]
        })
        for title in job_titles:
            JobTitle.objects.get_or_create(name=title)
        for _code, name, city, region in [
            ('CTR-CAI', 'مركز تدريب القاهرة', 'مدينة نصر', 'القاهرة'),
            ('CTR-ALX', 'مركز تدريب الإسكندرية', 'سيدي جابر', 'الإسكندرية'),
            ('CTR-GIZ', 'مركز تدريب الجيزة', 'الدقي', 'الدلتا'),
        ]:
            governorate = Governorate.objects.filter(name__in=[city, region]).first() or Governorate.objects.first()
            city_obj = City.objects.filter(name=city).first()
            center, _ = TrainingCenter.objects.update_or_create(
                name=name,
                defaults={
                    'governorate': governorate, 'city': city_obj,
                    'address': f'{city} — {name}', 'status': Statuses.ACTIVE,
                    'manager_name': 'مسئول المركز', 'working_days': 'الأحد — الخميس',
                    'working_hours': '8:00 — 16:00',
                },
            )
            for hall_name, hall_type, capacity in [
                ('قاعة 1', 'Lecture', 30), ('معمل حاسب', 'Lab', 20), ('ورشة عمل', 'Workshop', 15),
            ]:
                Hall.objects.update_or_create(
                    center=center, name=hall_name,
                    defaults={'hall_type': hall_type, 'capacity': capacity, 'status': Statuses.AVAILABLE},
                )
            for equipment in EquipmentType.objects.all()[:4]:
                CenterEquipment.objects.update_or_create(
                    center=center, equipment_type=equipment, hall=None,
                    defaults={'total_qty': 10, 'usable_qty': 8, 'status': Statuses.AVAILABLE,
                             'placement_type': NameOf.SHARED},
                )

    def _seed_training(self):
        from training.models import ExternalEntity, ExternalEntityType
        center = TrainingCenter.objects.order_by('id').first()
        for label in ('جامعة', 'معهد', 'مركز تدريب', 'شركة', 'أخرى'):
            ExternalEntityType.objects.get_or_create(name=label)
        type_map = {t.name: t for t in ExternalEntityType.objects.all()}
        for name, type_label in [('معهد الإدارة العامة', 'معهد'), ('شركة الخبرة للتدريب', 'شركة')]:
            ExternalEntity.objects.get_or_create(name=name, defaults={
                'entity_type': type_map[type_label], 'status': Statuses.ACCREDITED})
        programs = []
        for name, category_name, pass_method, days, hours, pass_score, attendance in PROGRAMS:
            category = TrainingCategory.objects.filter(name=category_name).first()
            program, _ = TrainingProgram.objects.update_or_create(
                name=name,
                defaults={
                    'category': category, 'description': f'برنامج {name}',
                    'objectives': f'تمكين المشاركين من مهارات {name}',
                    'allowed_delivery_type': 'Both', 'suggested_days': days, 'suggested_hours': hours,
                    'recommended_capacity': 25, 'pass_method': pass_method,
                    'min_attendance_percent': attendance or None, 'pass_score': pass_score or None,
                    'status': Statuses.APPROVED,
                },
            )
            programs.append(program)
        start = date.today() + timedelta(days=14)
        year = (start + timedelta(days=4)).year
        start = max(start, date(year, 1, 1))
        plan, _ = TrainingPlan.objects.get_or_create(
            name=f'الخطة التدريبية {year}', defaults={
                'year': year, 'start_date': date(year, 1, 1), 'end_date': date(year, 12, 31),
                'estimated_budget': 250000, 'status': Statuses.APPROVED,
            },
        )
        # وحدات تنظيمية حقيقية من SAP بها موظفون — لا أكواد ثابتة
        from django.db.models import Count
        unit_rows = list(
            Employee.objects.exclude(org_unit_code='')
            .values('org_unit_code').annotate(n=Count('id')).order_by('-n')[:50]
        )
        # بعض أكواد وحدات الموظفين لا تقابل OrgUnit محليًا — نأخذ أول 3 موجودة فعلًا
        # مرتبة حسب عدد الموظفين
        units_by_code = {
            unit.code: unit for unit in OrgUnit.objects.filter(
                code__in=[row['org_unit_code'] for row in unit_rows], is_active=True)
        }
        sample_units = [
            units_by_code[row['org_unit_code']] for row in unit_rows
            if row['org_unit_code'] in units_by_code
        ][:3]
        if not sample_units:
            sample_units = list(OrgUnit.objects.filter(is_active=True)[:3])
        # مدربون ومنسقون من موظفين حقيقيين مسحوبين من SAP
        self._seed_people(sample_units)
        items = []
        for program in programs[:3]:
            item, _ = TrainingPlanItem.objects.get_or_create(
                plan=plan, title=f'تنفيذ برنامج {program.name}',
                defaults={'program': program, 'source_type': 'CentralInitiative',
                          'initiative_reason': 'تنمية المهارات ضمن الخطة السنوية',
                          'estimated_cost': 40000, 'status': Statuses.PLANNED,
                          'period_from': plan.start_date, 'period_to': plan.end_date},
            )
            items.append(item)
            if item.source_type == 'CentralInitiative':
                PlanItemInitiativeSettings.objects.get_or_create(
                    plan_item=item, defaults={'target_count': 25, 'groups_count': 1})
            for unit in sample_units[:2]:
                item.units.add(unit)
            if program.target_jobs.exists():
                item.jobs.add(program.target_jobs.first())
        cycle, _ = NeedsSurveyCycle.objects.get_or_create(
            name=f'حصر احتياجات {year}', defaults={
                'target_year': year, 'start_date': date.today(), 'end_date': date.today() + timedelta(days=30),
                'status': Statuses.OPEN, 'instructions': 'يرجى إدخال الاحتياجات التدريبية للوحدة.',
            },
        )
        seed_request, _ = NeedsSurveyRequest.objects.get_or_create(
            cycle=cycle, title='طلب حصر تجريبي',
            defaults={
                'approver_org_unit_code': sample_units[0].code if sample_units else '',
                'approver_org_unit_name': sample_units[0].name if sample_units else '',
                'status': 'Pending',
            },
        )
        for unit in sample_units:
            row, _ = NeedsSurveyUnit.objects.get_or_create(
                cycle=cycle, org_unit_code=unit.code,
                defaults={'request': seed_request, 'org_unit_name': unit.name,
                          'manager_name': unit.manager_name,
                          'include_sub_units': True},
            )
            if row.request_id is None:
                row.request = seed_request
                row.save(update_fields=['request'])
            TrainingNeed.objects.get_or_create(
                cycle=cycle, org_unit_code=unit.code, title=f'احتياج {unit.name}',
                defaults={'org_unit_name': unit.name, 'source': 'Management',
                          'priority': 'Medium',
                          'target_count': 10, 'status': Statuses.NEED_SENT,
                          'required_outcome': 'تحسين الأداء', 'submitted_by': 'seed',
                          'submitted_at': timezone.now()},
            )
        program, item = programs[0], items[0]
        # احتفظ بالدفعة القديمة كما هي عند إعادة التهيئة بعد ترقية النظام.
        legacy_name = f'تنفيذ {program.name} — دفعة يناير'
        if (sample_units and center and item.source_type == 'CentralInitiative'
                and not item.events.exists() and not TrainingEvent.objects.filter(name=legacy_name).exists()
                and not item.validate_event_allocation(25, start, start + timedelta(days=4),
                                                       NameOf.INTERNAL, program)):
            event = TrainingEvent.objects.create(
                name=f'تنفيذ {program.name} — {year}', program=program,
                source=NameOf.FROM_PLAN, plan_item=item, delivery_type=NameOf.INTERNAL,
                start_date=start, end_date=start + timedelta(days=4),
                target_count=25, owner_name='مسئول الأحداث', status=Statuses.DRAFT,
            )
            group = EventGroup.objects.create(
                event=event, name='المجموعة الأولى', start_date=event.start_date,
                end_date=event.end_date, capacity=event.target_count, center=center,
                hall=center.halls.filter(capacity__gte=event.target_count).first(),
                status=Statuses.PLANNED,
            )
            trainer = Trainer.objects.first()
            if trainer:
                GroupTrainer.objects.get_or_create(
                    group=group, trainer=trainer,
                    defaults={'trainer_file_number': trainer.file_number,
                              'trainer_name': trainer.full_name, 'calculated_hours': 20},
                )
            coordinator = Coordinator.objects.first()
            if coordinator:
                GroupCoordinator.objects.get_or_create(
                    group=group, coordinator=coordinator,
                    defaults={'coordinator_file_number': coordinator.file_number,
                              'name': coordinator.full_name, 'role': 'Primary', 'calculated_hours': 20},
                )
            target_unit = sample_units[0]
            target = EventTargetUnit.objects.create(
                event=event, org_unit_code=target_unit.code, org_unit_name=target_unit.name,
                required_count=group.capacity, last_nomination_date=timezone.now() + timedelta(days=7))
            GroupTargetAllocation.objects.create(group=group, target_unit=target,
                                                 allocated_count=group.capacity)
            NominationRequest.objects.create(
                event=event, org_unit_code=target_unit.code, target_unit=target,
                org_unit_name=target_unit.name, requested_count=group.capacity,
                status=Statuses.OPEN, deadline=target.last_nomination_date)
            TrainingPlanItem.refresh_many([item], persist=True)
            employees = Employee.objects.filter(org_unit_code=target_unit.code)[:3]
            for employee in employees:
                Nomination.objects.get_or_create(
                    event=event, employee_file_number=employee.file_number,
                    defaults={'group': group, 'target_unit': target,
                              'employee_name': employee.full_name, 'job_title': employee.job_title,
                              'org_unit_code': employee.org_unit_code,
                              'org_unit_name': employee.org_unit_name, 'status': 'Confirmed',
                              'confirmed_at': timezone.now(), 'nominated_by': 'seed'},
                )
        for code, title, unit_name, grade in ANNOUNCEMENTS:
            Announcement.objects.get_or_create(
                code=code, defaults={'job_title': title, 'unit_name': unit_name, 'grade': grade,
                                     'status': 'open', 'from_date': date.today(),
                                     'to_date': date.today() + timedelta(days=30)},
            )
        for definition in REQUEST_TYPES:
            RequestType.objects.update_or_create(code=definition['code'], defaults=definition)

    def _seed_people(self, units):
        """مدربون ومنسقون تجريبيون من موظفين حقيقيين مسحوبين من SAP."""

        unit_codes = [unit.code for unit in units]
        employees = list(
            Employee.objects.filter(org_unit_code__in=unit_codes).exclude(job_title='')
            .order_by('file_number')[:10]
        ) or list(Employee.objects.exclude(job_title='').order_by('file_number')[:10])
        if not employees:
            return
        programs = list(TrainingProgram.objects.all()[:3])
        centers = list(TrainingCenter.objects.all()[:3])
        types = [NameOf.INTERNAL, NameOf.EXTERNAL, NameOf.BOTH, NameOf.INTERNAL]
        for index, emp in enumerate(employees[:6]):
            trainer, _ = Trainer.objects.get_or_create(
                file_number=emp.file_number,
                defaults={
                    'full_name': emp.full_name, 'job_title': emp.job_title,
                    'org_unit_code': emp.org_unit_code, 'org_unit_name': emp.org_unit_name,
                    'phone': emp.phone, 'email': emp.email,
                    'years_experience': 5 + index, 'qualifications': emp.qualification or 'بكالوريوس',
                    'accreditation_date': date.today() - timedelta(days=365),
                    'status': Statuses.ACCREDITED,
                },
            )
            if programs:
                trainer.programs.add(programs[index % len(programs)])
        for index, emp in enumerate(employees[6:10]):
            coordinator, _ = Coordinator.objects.get_or_create(
                file_number=emp.file_number,
                defaults={
                    'full_name': emp.full_name, 'job_title': emp.job_title,
                    'coordination_type': types[index % len(types)],
                    'start_date': date.today() - timedelta(days=30), 'is_active': True,
                },
            )
            if centers:
                coordinator.centers.add(centers[index % len(centers)])

    def _seed_admin(self):
        admin_role = Role.objects.get(code='Admin')
        user, created = User.objects.get_or_create(
            username='admin',
            defaults={
                'full_name': 'مدير النظام',
                'is_staff': True,
                'is_superuser': True,
                'is_active': True,
                'org_unit': OrgUnit.objects.filter(is_active=True, parent__isnull=True).first(),
            },
        )
        if created:
            user.set_password('Aa987654321')
            user.save(update_fields=['password'])
            user.roles.set([admin_role])

    def _seed_announcements(self):
        pass
