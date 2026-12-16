from django.db import migrations


ORPHAN_REASON = (
    'أُعيد تصنيف البند إلى مبادرة مركزية تلقائيًا لأنه كان مصدره «من احتياجات» '
    'دون أي احتياج مرتبط. راجع بياناته وحدّثها إن لزم.'
)


def repair_orphan_need_items(apps, schema_editor):
    """يصلح بنود الخطة التي مصدرها «من احتياجات» بلا أي احتياج مرتبط.

    يحوّلها إلى مبادرة مركزية مع إعدادات مستمدة من أحداثها إن وجدت، حتى لا
    يبقى بند مخالف لقاعدة: مصدر «من احتياجات» يستلزم احتياجًا واحدًا على الأقل.
    """
    PlanItem = apps.get_model('training', 'TrainingPlanItem')
    PlanItemNeed = apps.get_model('training', 'PlanItemNeed')
    InitiativeSettings = apps.get_model('training', 'PlanItemInitiativeSettings')
    TrainingEvent = apps.get_model('training', 'TrainingEvent')

    orphans = PlanItem.objects.filter(source_type='Need').exclude(
        pk__in=PlanItemNeed.objects.values('plan_item_id'))

    for item in orphans.iterator():
        events = list(TrainingEvent.objects.filter(plan_item_id=item.pk))
        target = next(
            (event.target_count for event in events if event.target_count), 25)
        delivery = next(
            (event.delivery_type for event in events if event.delivery_type),
            'Internal')
        item.source_type = 'CentralInitiative'
        item.initiative_reason = ORPHAN_REASON
        item.save(update_fields=['source_type', 'initiative_reason'])
        InitiativeSettings.objects.update_or_create(
            plan_item_id=item.pk,
            defaults={
                'delivery_type': delivery,
                'target_count': target,
                'groups_count': 1,
                'priority': 'Medium',
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0034_plan_item_initiative_settings'),
    ]

    operations = [
        migrations.RunPython(repair_orphan_need_items, migrations.RunPython.noop),
    ]
