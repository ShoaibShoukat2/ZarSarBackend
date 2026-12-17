from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0011_company_gmail'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='link',
            field=models.URLField(blank=True, default='', max_length=500),
        ),
    ]
