from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('sap', '0001_initial'),
    ]

    operations = [
        migrations.DeleteModel(name='InboundResult'),
    ]