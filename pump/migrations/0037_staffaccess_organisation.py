from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pump', '0036_usertwofactor_loginattempttracker'),
    ]

    operations = [
        migrations.AddField(
            model_name='staffaccess',
            name='organisation',
            field=models.CharField(
                choices=[('station1', 'Hamara Pump Narai'), ('station2', 'Shree Govind KSK')],
                default='station1',
                max_length=32,
            ),
        ),
    ]
