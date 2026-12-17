from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0010_review_per_member'),
    ]

    operations = [
        migrations.AddField(
            model_name='companysettings',
            name='gmail',
            field=models.EmailField(blank=True, default='', max_length=254),
        ),
    ]
