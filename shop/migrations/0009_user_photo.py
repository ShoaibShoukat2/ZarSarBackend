from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0008_task_room'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='photo',
            field=models.ImageField(blank=True, upload_to='avatars/'),
        ),
    ]
