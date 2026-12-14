from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0004_parcel_tracking'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='parcel_location',
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name='user',
            name='parcel_confirmed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='parcelevent',
            name='location',
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.CreateModel(
            name='ParcelDelivery',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('tracking_id', models.CharField(max_length=40)),
                ('courier', models.CharField(blank=True, max_length=20)),
                ('status', models.CharField(default='Delivered', max_length=40)),
                ('location', models.CharField(blank=True, max_length=160)),
                ('history', models.JSONField(blank=True, default=list)),
                ('confirmed_at', models.DateTimeField()),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='parcel_deliveries', to='shop.user')),
            ],
            options={
                'ordering': ['-confirmed_at'],
            },
        ),
    ]
