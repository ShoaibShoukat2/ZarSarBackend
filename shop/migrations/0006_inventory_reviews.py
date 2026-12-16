from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def mark_existing_sold(apps, schema_editor):
    Order = apps.get_model('shop', 'Order')
    Order.objects.filter(status__in=['approved', 'packed', 'dispatched', 'delivered']).update(stock_taken=True)


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0005_parcel_receipt'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='low_stock',
            field=models.PositiveIntegerField(default=5),
        ),
        migrations.AddField(
            model_name='product',
            name='stock_qty',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='order',
            name='stock_taken',
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name='Review',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('rating', models.PositiveSmallIntegerField()),
                ('body', models.TextField()),
                ('status', models.CharField(
                    choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected')],
                    default='pending',
                    max_length=20,
                )),
                ('status_note', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='review',
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.RunPython(mark_existing_sold, migrations.RunPython.noop),
    ]
