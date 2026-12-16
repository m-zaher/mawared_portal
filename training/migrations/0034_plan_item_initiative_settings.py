from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def move_initiative_settings(apps, schema_editor):
    PlanItem = apps.get_model('training', 'TrainingPlanItem')
    InitiativeSettings = apps.get_model('training', 'PlanItemInitiativeSettings')
    for item in PlanItem.objects.filter(source_type='CentralInitiative').iterator():
        InitiativeSettings.objects.create(
            plan_item_id=item.pk,
            delivery_type=item.delivery_type,
            target_count=item.target_count,
            groups_count=item.groups_count,
            priority=item.priority,
        )
    PlanVersion = apps.get_model('training', 'TrainingPlanVersion')
    for version in PlanVersion.objects.iterator():
        snapshot = version.snapshot or {}
        changed = False
        for item in snapshot.get('items', []):
            if item.get('needs'):
                for field in ('delivery_type', 'target_count', 'groups_count', 'priority'):
                    if field in item:
                        item.pop(field)
                        changed = True
        if changed:
            version.snapshot = snapshot
            version.save(update_fields=['snapshot'])


def restore_initiative_settings(apps, schema_editor):
    PlanItem = apps.get_model('training', 'TrainingPlanItem')
    InitiativeSettings = apps.get_model('training', 'PlanItemInitiativeSettings')
    for setting in InitiativeSettings.objects.select_related('plan_item').iterator():
        item = setting.plan_item
        item.delivery_type = setting.delivery_type
        item.target_count = setting.target_count
        item.groups_count = setting.groups_count
        item.priority = setting.priority
        item.save(update_fields=[
            'delivery_type', 'target_count', 'groups_count', 'priority',
        ])


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0033_trainingplanitem_sort_order'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlanItemInitiativeSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='تاريخ الإنشاء')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='تاريخ التحديث')),
                ('delivery_type', models.CharField(
                    choices=[('Internal', 'داخلي'), ('External', 'خارجي')],
                    default='Internal', max_length=20, verbose_name='نوع التدريب')),
                ('target_count', models.PositiveIntegerField(default=1, verbose_name='العدد المستهدف')),
                ('groups_count', models.PositiveIntegerField(default=1, verbose_name='عدد المجموعات')),
                ('priority', models.CharField(
                    choices=[('High', 'مرتفعة'), ('Medium', 'متوسطة'), ('Low', 'منخفضة')],
                    default='Medium', max_length=20, verbose_name='الأولوية')),
                ('created_by', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL)),
                ('plan_item', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='initiative_settings', to='training.trainingplanitem')),
            ],
            options={
                'verbose_name': 'إعدادات مبادرة بند الخطة',
                'verbose_name_plural': 'إعدادات مبادرات بنود الخطة',
            },
        ),
        migrations.RunPython(move_initiative_settings, restore_initiative_settings),
        migrations.RemoveField(model_name='trainingplanitem', name='delivery_type'),
        migrations.RemoveField(model_name='trainingplanitem', name='target_count'),
        migrations.RemoveField(model_name='trainingplanitem', name='groups_count'),
        migrations.RemoveField(model_name='trainingplanitem', name='priority'),
    ]
