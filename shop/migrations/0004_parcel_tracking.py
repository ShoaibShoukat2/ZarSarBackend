from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0003_remove_demo_login'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='approved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='user',
            name='parcel_tracking_id',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name='user',
            name='courier',
            field=models.CharField(
                blank=True,
                choices=[
                    ('tcs', 'TCS'),
                    ('leopards', 'Leopards'),
                    ('postex', 'PostEx'),
                    ('trax', 'Trax'),
                    ('mp', 'M&P'),
                    ('daewoo', 'Daewoo Fastex'),
                ],
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='user',
            name='parcel_status',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name='user',
            name='parcel_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='user',
            name='parcel_sync_note',
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='postex_token',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='tcs_token',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='leopards_api_key',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='leopards_api_password',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='trax_api_key',
            field=models.TextField(blank=True),
        ),
        migrations.CreateModel(
            name='ParcelEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(max_length=40)),
                ('detail', models.CharField(blank=True, max_length=240)),
                ('happened_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='parcel_events', to='shop.user')),
            ],
            options={
                'ordering': ['-happened_at', '-id'],
            },
        ),
    ]
