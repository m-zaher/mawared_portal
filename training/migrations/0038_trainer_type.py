from django.db import migrations, models


def preserve_external_trainers(apps, schema_editor):
    Trainer = apps.get_model('training', 'Trainer')
    Assignment = apps.get_model('training', 'GroupTrainer')
    alias = schema_editor.connection.alias
    external = Assignment.objects.using(alias).filter(assignment_type='External').values('trainer_id')
    internal = Assignment.objects.using(alias).filter(assignment_type='Internal').values('trainer_id')
    Trainer.objects.using(alias).filter(pk__in=external).exclude(pk__in=internal).update(trainer_type='External')


class Migration(migrations.Migration):
    dependencies = [('training', '0037_alter_rewardstatement_month')]
    operations = [
        migrations.AddField('trainer', 'trainer_type', models.CharField(
            'نوع المدرب', max_length=20, default='Internal',
            choices=[('Internal', 'داخلي'), ('External', 'خارجي')])),
        migrations.RunPython(preserve_external_trainers, migrations.RunPython.noop),
    ]
