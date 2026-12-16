from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0039_groupequipment_supply_center'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='externaltrainingrequest',
            name='attachment',
        ),
    ]
