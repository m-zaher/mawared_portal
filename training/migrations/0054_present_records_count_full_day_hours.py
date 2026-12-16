# Generated manually — «حاضر» يُحتسب بساعات اليوم كاملة (ساعات الجلسات المحتسبة)
# بدل احتساب فرق وقتَي الحضور والانصراف. يُصحّح السجلات الموجودة ثم يعيد احتساب
# النسب والنتائج لكل المجموعات.

from decimal import Decimal

from django.db import migrations


def present_full_day_hours(apps, schema_editor):
    from training.models import AttendanceRecord, EventGroup
    from training.views.operations import day_training_hours, recalculate_attendance

    groups = set()
    records = (AttendanceRecord.objects
               .filter(status='Present')
               .select_related('sheet__day')
               .prefetch_related('sheet__day__sessions'))
    for record in records.iterator(chunk_size=500):
        day = record.sheet.day
        groups.add(day.group_id)
        scheduled = day_training_hours(day)
        if scheduled > 0:
            hours = scheduled
        elif record.check_in and record.check_out:
            minutes = (record.check_out.hour * 60 + record.check_out.minute
                       - record.check_in.hour * 60 - record.check_in.minute)
            hours = (Decimal(minutes) / 60).quantize(Decimal('0.01')) if minutes > 0 else record.actual_hours
        else:
            hours = record.actual_hours
        if hours != record.actual_hours:
            record.actual_hours = hours
            record.save(update_fields=['actual_hours', 'updated_at'])

    for group in EventGroup.objects.filter(pk__in=groups).iterator():
        recalculate_attendance(group)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0053_recalculate_attendance_after_sheet_approval_removal'),
    ]

    operations = [
        migrations.RunPython(present_full_day_hours, migrations.RunPython.noop),
    ]
