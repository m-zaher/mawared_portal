from django.db import migrations, models
from django.db.models import Q


def remove_need_grouping_data(apps, schema_editor):
    training_need = apps.get_model('training', 'TrainingNeed')
    plan_item = apps.get_model('training', 'TrainingPlanItem')
    notification = apps.get_model('core', 'Notification')
    audit_log = apps.get_model('core', 'AuditLog')

    training_need.objects.filter(status='NeedGrouped').update(status='Approved')
    plan_item.objects.filter(source_type='NeedGroup').update(source_type='Need')
    notification.objects.filter(
        Q(subject_type__in=['NeedGroup', 'Group'])
        | Q(url__icontains='need-groups')
        | Q(template_code__istartswith='need_group')
    ).delete()
    audit_log.objects.filter(
        Q(entity__in=['NeedGroup', 'Group']) | Q(path__icontains='need-groups')
    ).delete()


def remove_need_group_content_type(apps, schema_editor):
    content_type = apps.get_model('contenttypes', 'ContentType')
    content_type.objects.filter(app_label='training', model='needgroup').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_notification_attempts_notification_error_and_more'),
        ('training', '0027_needssurveyrequest_code'),
    ]

    operations = [
        migrations.RunPython(remove_need_grouping_data, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='trainingneed',
            name='group',
        ),
        migrations.AlterField(
            model_name='trainingneed',
            name='status',
            field=models.CharField(
                choices=[
                    ('Draft', 'مسودة'),
                    ('NeedSent', 'بانتظار اعتماد الجهة'),
                    ('PendingReview', 'قيد مراجعة التدريب'),
                    ('Approved', 'معتمد من التدريب'),
                    ('NeedReturned', 'معاد للاستكمال'),
                    ('NeedInquiry', 'استفسار'),
                    ('NeedExcluded', 'مستبعد'),
                    ('NeedConverted', 'مرتبط بخطة'),
                    ('PlannedExecution', 'مخطط للتنفيذ'),
                    ('Executed', 'تم التنفيذ'),
                ],
                default='Draft', max_length=20, verbose_name='الحالة',
            ),
        ),
        migrations.AlterField(
            model_name='trainingplanitem',
            name='source_type',
            field=models.CharField(
                choices=[('Need', 'من احتياج'), ('CentralInitiative', 'مبادرة مركزية')],
                default='Need', max_length=20, verbose_name='مصدر البند',
            ),
        ),
        migrations.DeleteModel(
            name='NeedGroup',
        ),
        migrations.RunPython(remove_need_group_content_type, migrations.RunPython.noop),
    ]
