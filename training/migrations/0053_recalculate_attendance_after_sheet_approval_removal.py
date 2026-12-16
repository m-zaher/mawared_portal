# Generated manually — يعيد احتساب نسب الحضور ونتائج المتدربين لكل المجموعات
# بعد إسقاط اعتماد كشف الحضور (أصبحت السجلات المحفوظة تُحتسب مباشرة).

from django.db import migrations


def recalculate_all_groups(apps, schema_editor):
    from training.models import EventGroup
    from training.views.operations import recalculate_attendance

    for group in EventGroup.objects.all().iterator():
        if group.attendance_sheets.exists():
            recalculate_attendance(group)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0052_remove_attendancesheet_training_at_group_i_fc8a51_idx_and_more'),
    ]

    operations = [
        migrations.RunPython(recalculate_all_groups, migrations.RunPython.noop),
    ]
