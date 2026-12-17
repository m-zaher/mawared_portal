from __future__ import annotations

from datetime import date

from django.db import IntegrityError
from django.db.models import Q
from django.utils import timezone

from accounts.models import Employee, OrgUnit, User
from core.services import audit
from training.models import (
    AssessmentScore, AttendanceRecord, Certificate, Coordinator, EventTargetUnit,
    IndividualTrainingRequest, ExternalTrainingRequest, JobTitle, NeedsSurveyDelegation,
    NeedsSurveyRequest, NeedsSurveyUnit, Nomination, NominationApology,
    NominationDelegation, NominationRequest, NominationRequestDelegate, RewardStatementLine,
    SapSyncLog, ScientificMaterial, Trainer, TrainingCenter, TrainingNeed, TrainingResult,
)


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _begin(entity, actor):
    return SapSyncLog.objects.create(
        entity=entity, direction='Inbound', triggered_by=getattr(actor, 'username', ''),
        status='Failed',
    )


def _fail(log, result):
    log.message = result.error
    log.finished_at = timezone.now()
    log.duration_ms = result.elapsed_ms
    log.save()
    return result, log


def _finish(log, result, counts):
    log.received = counts['received']
    log.created = counts['created']
    log.updated = counts['updated']
    log.skipped = counts['skipped']
    log.status = 'Success'
    log.finished_at = timezone.now()
    log.duration_ms = result.elapsed_ms
    log.save()


def _items(result):
    return result.data.get('items', []) if isinstance(result.data, dict) else []


def _refresh_identity(queryset, fields):
    """يحدّث النسخ المحلية للمدربين والمنسقين من ذاكرة الموظفين المسحوبة من SAP."""
    records = list(queryset)
    employees = Employee.objects.in_bulk(
        [record.file_number for record in records], field_name='file_number')
    now = timezone.now()
    changed = 0
    for record in records:
        employee = employees.get(record.file_number)
        if employee is None:
            continue
        for field in fields:
            setattr(record, field, getattr(employee, field))
        record.sap_synced_at = now
        record.save(update_fields=[*fields, 'sap_synced_at'])
        changed += 1
    return changed


# ---------------------------------------------------------------------------
# مزامنة النسخ المحلية لبيانات SAP في السجلات التشغيلية
#
# كثير من السجلات تخزّن اسم الموظف/المدير/الوحدة وقت إنشائها. هذه الجداول
# تعرّف أين توجد كل نسخة ومصدرها، فتُحدَّث تلقائيًا بعد كل سحب من SAP —
# فيبقى الاسم المعروض متسقًا مع المصدر بدل أن يبقى قديمًا بعد تغيير الاسم هناك.
# القاعدة: المفاتيح (أرقام الملفات/أكواد الوحدات) لا تُمس — تبقى كما سُجّلت
# وقت العملية — والأسماء الوصفية فقط تتبع المصدر الحالي.
# ---------------------------------------------------------------------------

# (الموديل، حقل رقم الملف، حقل الاسم) — الاسم يتبع Employee.full_name
_EMPLOYEE_NAME_FIELDS = [
    (User, 'employee_file_number', 'full_name'),
    (Nomination, 'employee_file_number', 'employee_name'),
    (AttendanceRecord, 'employee_file_number', 'employee_name'),
    (AssessmentScore, 'employee_file_number', 'employee_name'),
    (TrainingResult, 'employee_file_number', 'employee_name'),
    (Certificate, 'employee_file_number', 'employee_name'),
    (IndividualTrainingRequest, 'employee_file_number', 'employee_name'),
    (ExternalTrainingRequest, 'employee_file_number', 'employee_name'),
    (RewardStatementLine, 'file_number', 'full_name'),
    (NominationApology, 'substitute_file_number', 'substitute_name'),
    (ScientificMaterial, 'content_owner_file_number', 'content_owner_name'),
]

# (الموديل، حقل رقم الملف، حقل الوظيفة) — الوظيفة تتبع Employee.job_title
_EMPLOYEE_JOB_FIELDS = [
    (Nomination, 'employee_file_number', 'job_title'),
    (IndividualTrainingRequest, 'employee_file_number', 'job_title'),
    (ExternalTrainingRequest, 'employee_file_number', 'job_title'),
]

# (الموديل، حقل كود الوحدة، حقل الاسم) — اسم الوحدة يتبع OrgUnit.name بالكود نفسه
_ORG_NAME_FIELDS = [
    (NeedsSurveyRequest, 'approver_org_unit_code', 'approver_org_unit_name'),
    (NeedsSurveyUnit, 'org_unit_code', 'org_unit_name'),
    (TrainingNeed, 'org_unit_code', 'org_unit_name'),
    (EventTargetUnit, 'org_unit_code', 'org_unit_name'),
    (NominationRequest, 'org_unit_code', 'org_unit_name'),
    (Nomination, 'org_unit_code', 'org_unit_name'),
    (NominationDelegation, 'to_org_unit_code', 'to_org_unit_name'),
    (AttendanceRecord, 'org_unit_code', 'org_unit_name'),
    (TrainingResult, 'org_unit_code', 'org_unit_name'),
    (IndividualTrainingRequest, 'org_unit_code', 'org_unit_name'),
    (ExternalTrainingRequest, 'org_unit_code', 'org_unit_name'),
]

# (الموديل، حقل رقم الملف، حقل الاسم) — أسماء المديرين تتبع Employee.full_name
_MANAGER_NAME_FIELDS = [
    (OrgUnit, 'manager_file_number', 'manager_name'),
    (Employee, 'manager_file_number', 'manager_name'),
    (Employee, 'manager_2nd_file_number', 'manager_2nd_name'),
    (TrainingCenter, 'manager_file_number', 'manager_name'),
    (TrainingCenter, 'alternate_manager_file_number', 'alternate_manager_name'),
    (NeedsSurveyUnit, 'manager_file_number', 'manager_name'),
    (NominationRequest, 'manager_file_number', 'manager_name'),
    (NominationDelegation, 'from_manager_file_number', 'from_manager_name'),
    (NominationDelegation, 'to_manager_file_number', 'to_manager_name'),
]


def _refresh_copies(model, key_field, sources, lookup):
    """يحدّث الحقول المنسوخة في model عندما يتغيّر المصدر.
    sources: {حقل_السجل: حقل_المصدر} — يُحدَّث الحقل فقط عند اختلاف القيمة."""
    records = model.objects.exclude(**{key_field: ''}).exclude(**{f'{key_field}__isnull': True})
    dirty = []
    dirty_fields = set()
    for record in records.iterator(chunk_size=500):
        source = lookup.get(getattr(record, key_field) or '')
        if source is None:
            continue
        changed = False
        for target, source_field in sources.items():
            value = getattr(source, source_field) or ''
            if getattr(record, target) != value:
                setattr(record, target, value)
                changed = True
                dirty_fields.add(target)
        if changed:
            dirty.append(record)
    if dirty:
        model.objects.bulk_update(dirty, sorted(dirty_fields), batch_size=500)
    return len(dirty)


def refresh_identity_copies():
    """يعيد مزامنة كل النسخ المحلية لأسماء/وظائف/وحدات SAP بعد كل سحب.
    يُستدعى من نهاية sync_org_units وsync_employees — idempotent ولا يلمس
    المفاتيح أو السجلات التي لا يوجد لها مقابل في SAP."""
    employees = {row.file_number: row for row in Employee.objects.all()}
    units = {row.code: row for row in OrgUnit.objects.all()}

    for model, key, name_field in _EMPLOYEE_NAME_FIELDS:
        _refresh_copies(model, key, {name_field: 'full_name'}, employees)
    for model, key, job_field in _EMPLOYEE_JOB_FIELDS:
        _refresh_copies(model, key, {job_field: 'job_title'}, employees)
    for model, code_field, name_field in _ORG_NAME_FIELDS:
        _refresh_copies(model, code_field, {name_field: 'name'}, units)
    for model, key, name_field in _MANAGER_NAME_FIELDS:
        _refresh_copies(model, key, {name_field: 'full_name'}, employees)

    # أسماء المفوَّضين تتبع حساب المستخدم المحلي (أو الموظف المرتبط به)
    users = {row.username: row for row in User.objects.all()}
    for model, has_employee_key in (
        (NeedsSurveyDelegation, False),
        (NominationRequestDelegate, True),
    ):
        dirty = []
        for record in model.objects.all().iterator(chunk_size=500):
            employee = None
            if has_employee_key:
                employee = employees.get(record.employee_file_number or '')
            name = (employee.full_name if employee
                    else (users.get(record.username).display_name
                          if users.get(record.username) else ''))
            if name and record.full_name != name:
                record.full_name = name
                dirty.append(record)
        if dirty:
            model.objects.bulk_update(dirty, ['full_name'], batch_size=500)

    # المسار التنظيمي للموظف يتبع الوحدة المسجّلة لديه حاليًا
    dirty = []
    for employee in Employee.objects.exclude(org_unit_code='').iterator(chunk_size=500):
        unit = units.get(employee.org_unit_code)
        if unit is not None and employee.org_unit_path != (unit.path or ''):
            employee.org_unit_path = unit.path or ''
            dirty.append(employee)
    if dirty:
        Employee.objects.bulk_update(dirty, ['org_unit_path'], batch_size=500)


def sync_org_units(client, *, actor=None, request=None):
    log = _begin('OrgUnits', actor)
    items = []
    page = 1
    while True:
        result = client.org_units(page=page, page_size=1000, active=None)
        if not result.ok:
            return _fail(log, result)
        batch = _items(result)
        items.extend(batch)
        if len(batch) < 1000:
            break
        page += 1
        if page > 50:  # حد أمان ضد التكرار اللامتناهي
            break
    created = updated = skipped = 0
    for item in items:
        code = str(item.get('code') or '').strip()
        if not code:
            skipped += 1
            continue
        defaults = {
            'name': item.get('name') or code,
            'parent_code': item.get('parentCode') or '',
            'unit_type': item.get('unitType') or '',
            'manager_file_number': item.get('managerFileNumber') or '',
            'manager_name': item.get('managerName') or '',
            'cost_center': item.get('costCenter') or '',
            'region': item.get('region') or '',
            'level': item.get('level'),
            'is_active': bool(item.get('isActive', True)),
            'sap_synced_at': timezone.now(),
        }
        try:
            row, was_created = OrgUnit.objects.update_or_create(code=code, defaults=defaults)
        except IntegrityError:
            # SAP قد يُرجع وحدتين بنفس الاسم تحت نفس الأب — القيد الفريد يمنعهما،
            # فتُحسب المتعارضة متخطاة بدل إسقاط المزامنة كلها.
            skipped += 1
            continue
        created += int(was_created)
        updated += int(not was_created)
    # إعادة بناء العلاقات والمسارات بعد اكتمال السحب —
    # parentCode قد يصل من SAP بصفر بادئ بينما كود الأب محفوظ بلا صفر.
    units = {unit.code: unit for unit in OrgUnit.objects.all()}
    units_by_norm = {code.lstrip('0') or code: unit for code, unit in units.items()}

    def _parent_of(unit):
        return units.get(unit.parent_code) or units_by_norm.get(
            (unit.parent_code or '').lstrip('0'))

    # ترتيب هرمي: نعالج الآباء قبل الأبناء حتى تُبنى المسارات كاملة.
    remaining = list(units.values())
    guard = 0
    while remaining and guard <= len(remaining):
        guard += 1
        progressed = False
        for unit in list(remaining):
            parent = _parent_of(unit)
            if parent is unit:
                unit.parent = None
                unit.path = unit.code
                unit.save(update_fields=['parent', 'path'])
                remaining.remove(unit)
                progressed = True
                continue
            if parent is not None and parent.pk in {u.pk for u in remaining} and not parent.path:
                continue  # الأب لم تُحسب مساره بعد
            unit.parent = parent
            unit.path = f'{parent.path or parent.code}/{unit.code}' if parent else unit.code
            unit.save(update_fields=['parent', 'path'])
            remaining.remove(unit)
            progressed = True
        if not progressed:
            break
    for unit in remaining:  # دورات أو آباء مفقودة — سجّلهم كجذور بدل ترك مسار قديم
        unit.parent = None
        unit.path = unit.code
        unit.save(update_fields=['parent', 'path'])

    counts = {'received': len(items), 'created': created, 'updated': updated, 'skipped': skipped}
    _finish(log, result, counts)
    refresh_identity_copies()
    audit(actor=actor, action='SapOrgUnitsSynced', module='system-admin', entity='SapSyncLog',
          entity_id=log.pk, details=f'{created} added, {updated} updated', request=request)
    return result, log


def _employee_file_numbers():
    """أرقام ملفات الموظفين المسحوبين من SAP — هوية المدرب/المنسق لا تُقبل إلا بوجودها."""
    return set(Employee.objects.values_list('file_number', flat=True))


def sync_employees(client, *, actor=None, request=None):
    log = _begin('Employees', actor)
    # SAP يُرجع الموظفين على صفحات — نجلبها كلها حتى لا تبقى سجلات محلية ناقصة
    items = []
    page = 1
    while True:
        result = client.employees(page=page, page_size=1000)
        if not result.ok:
            return _fail(log, result)
        batch = _items(result)
        items.extend(batch)
        if len(batch) < 1000:
            break
        page += 1

    created = updated = skipped = 0
    for item in items:
        file_number = str(item.get('fileNumber') or '').strip()
        if not file_number:
            skipped += 1
            continue
        defaults = {
            'full_name': item.get('fullName') or file_number,
            'job_title': item.get('jobTitle') or '',
            'job_code': item.get('jobCode') or '',
            'grade': item.get('grade') or '',
            'grade_code': item.get('gradeCode') or '',
            'qualification': item.get('qualification') or '',
            'specialization': item.get('specialization') or '',
            'qualification_year': item.get('qualificationYear'),
            'org_unit_code': item.get('orgUnitCode') or '',
            'org_unit_name': item.get('orgUnitName') or '',
            'manager_file_number': item.get('managerFileNumber') or '',
            'manager_name': item.get('managerName') or '',
            'manager_2nd_file_number': item.get('secondLevelManagerFileNumber') or '',
            'manager_2nd_name': item.get('secondLevelManagerName') or '',
            'phone': item.get('phone') or '',
            'email': item.get('email') or '',
            'employment_type': item.get('employmentType') or '',
            'hire_date': _date(item.get('hireDate')),
            'service_status': item.get('serviceStatus') or 'Active',
            'sap_synced_at': timezone.now(),
        }
        row, was_created = Employee.objects.update_or_create(file_number=file_number, defaults=defaults)
        created += int(was_created)
        updated += int(not was_created)

    counts = {'received': len(items), 'created': created, 'updated': updated, 'skipped': skipped}
    _finish(log, result, counts)
    refresh_identity_copies()
    audit(actor=actor, action='SapEmployeesSynced', module='system-admin', entity='SapSyncLog',
          entity_id=log.pk, details=f'{created} added, {updated} updated', request=request)
    return result, log


def sync_jobs(client, *, actor=None, request=None):
    log = _begin('Jobs', actor)
    # SAP يُرجع السجلات على صفحات — نجلبها كلها حتى لا تبقى وظائف ناقصة
    items = []
    result = None
    page = 1
    while True:
        result = client.jobs(page=page, page_size=1000)
        if not result.ok:
            return _fail(log, result)
        batch = _items(result)
        items.extend(batch)
        if len(batch) < 1000:
            break
        page += 1
        if page > 50:  # حد أمان ضد التكرار اللامتناهي
            break
    created = updated = skipped = 0
    for item in items:
        code = str(item.get('code') or '').strip()
        name = str(item.get('title') or item.get('name') or '').strip()
        if not code or not name:
            skipped += 1
            continue
        job = JobTitle.objects.filter(Q(sap_code=code) | Q(name=name)).first()
        if job is None:
            JobTitle.objects.create(sap_code=code, name=name, is_active=True)
            created += 1
        else:
            job.sap_code = code
            job.name = name
            job.is_active = True
            job.save(update_fields=['sap_code', 'name', 'is_active'])
            updated += 1

    counts = {'received': len(items), 'created': created, 'updated': updated, 'skipped': skipped}
    _finish(log, result, counts)
    audit(actor=actor, action='SapJobsSynced', module='system-admin', entity='SapSyncLog',
          entity_id=log.pk, details=f'{created} added, {updated} updated', request=request)
    return result, log


def sync_trainers(client, *, actor=None, request=None):
    log = _begin('Trainers', actor)
    # نفس منطق الوظائف — نجلب كل الصفحات حتى لا يبقى مدربون ناقصون
    items = []
    result = None
    page = 1
    while True:
        result = client.trainers(page=page, page_size=1000)
        if not result.ok:
            return _fail(log, result)
        batch = _items(result)
        items.extend(batch)
        if len(batch) < 1000:
            break
        page += 1
        if page > 50:  # حد أمان ضد التكرار اللامتناهي
            break
    employee_files = _employee_file_numbers()
    created = updated = skipped = 0
    for item in items:
        file_number = str(item.get('fileNumber') or '').strip()
        if not file_number or file_number not in employee_files:
            # نقطة Trainers قد تُرجع ملفات لا وجود لها في سجل موظفي SAP — تُتخطى
            skipped += 1
            continue
        # بيانات الهوية (الاسم/الوظيفة/الوحدة/التواصل) لا تُقرأ من هذه النقطة —
        # تُزامَن من سجل الموظف في SAP عبر _refresh_identity الذي يُنفَّذ afterward
        # على كل السجلات، فلا فائدة من كتابتها هنا.
        defaults = {
            'years_experience': item.get('yearsExperience'),
            'qualifications': item.get('qualifications') or '',
            'status': item.get('status') or 'Accredited',
            'sap_synced_at': timezone.now(),
        }
        accreditation = _date(item.get('accreditationDate'))
        if accreditation:
            defaults['accreditation_date'] = accreditation
        expiry = _date(item.get('accreditationExpiry'))
        if expiry:
            defaults['accreditation_expiry'] = expiry
        row, was_created = Trainer.objects.update_or_create(file_number=file_number, defaults=defaults)
        created += int(was_created)
        updated += int(not was_created)

    # الهوية تُزامَن من سجل الموظف في SAP لكل المدربين — نقطة Trainers لا تُرجعها
    updated += _refresh_identity(
        Trainer.objects.all(),
        ('full_name', 'job_title', 'org_unit_code', 'org_unit_name', 'phone', 'email'),
    )
    # سجل محلي لا يقابله موظف في SAP يُعلَّم غير نشط — الموظف هو مصدر الهوية الوحيد
    Trainer.objects.exclude(file_number__in=employee_files).exclude(status='Inactive').update(status='Inactive')
    counts = {'received': len(items), 'created': created, 'updated': updated, 'skipped': skipped}
    _finish(log, result, counts)
    audit(actor=actor, action='SapTrainersSynced', module='system-admin', entity='SapSyncLog',
          entity_id=log.pk, details=f'{created} added, {updated} updated', request=request)
    return result, log


def sync_coordinators(client, *, actor=None, request=None):
    log = _begin('Coordinators', actor)
    # نفس منطق الوظائف — نجلب كل الصفحات حتى لا يبقى منسقون ناقصون
    items = []
    result = None
    page = 1
    while True:
        result = client.coordinators(page=page, page_size=1000)
        if not result.ok:
            return _fail(log, result)
        batch = _items(result)
        items.extend(batch)
        if len(batch) < 1000:
            break
        page += 1
        if page > 50:  # حد أمان ضد التكرار اللامتناهي
            break
    employee_files = _employee_file_numbers()
    created = updated = skipped = 0
    for item in items:
        file_number = str(item.get('fileNumber') or '').strip()
        if not file_number or file_number not in employee_files:
            # نفس منطق المدربين — المنسق يجب أن يكون موظفًا معروفًا في SAP
            skipped += 1
            continue
        # الهوية تُزامَن من سجل الموظف في SAP — نقطة Coordinators لا تُرجعها بموثوقية
        defaults = {
            'coordination_type': item.get('coordinationType') or 'Internal',
            'is_active': bool(item.get('isActive', True)),
            'sap_synced_at': timezone.now(),
        }
        start = _date(item.get('startDate'))
        if start:
            defaults['start_date'] = start
        end = _date(item.get('endDate'))
        if end:
            defaults['end_date'] = end
        row, was_created = Coordinator.objects.update_or_create(file_number=file_number, defaults=defaults)
        created += int(was_created)
        updated += int(not was_created)

    updated += _refresh_identity(
        Coordinator.objects.all(),
        ('full_name', 'job_title'),
    )
    # سجل محلي لا يقابله موظف في SAP يُعلَّم غير نشط
    Coordinator.objects.exclude(file_number__in=employee_files).filter(is_active=True).update(is_active=False)
    counts = {'received': len(items), 'created': created, 'updated': updated, 'skipped': skipped}
    _finish(log, result, counts)
    audit(actor=actor, action='SapCoordinatorsSynced', module='system-admin', entity='SapSyncLog',
          entity_id=log.pk, details=f'{created} added, {updated} updated', request=request)
    return result, log
