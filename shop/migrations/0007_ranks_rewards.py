from decimal import Decimal

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def set_package_prices(apps, schema_editor):
    Product = apps.get_model('shop', 'Product')
    Product.objects.filter(slug__iexact='prime').update(price=Decimal('3000.00'))
    Product.objects.filter(slug__iexact='royal').update(price=Decimal('7000.00'))


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0006_inventory_reviews'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='seller_rank',
            field=models.CharField(default='bronze', max_length=20),
        ),
        migrations.CreateModel(
            name='RankReward',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('rank_code', models.CharField(max_length=20)),
                ('rank_label', models.CharField(max_length=40)),
                ('previous_label', models.CharField(max_length=40)),
                ('bonus', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=12)),
                ('claimed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rank_rewards', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['id'], 'unique_together': {('user', 'rank_code')}},
        ),
        migrations.CreateModel(
            name='WalletEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(max_length=20)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=12)),
                ('note', models.CharField(max_length=180)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='wallet_entries', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-created_at']},
        ),
        migrations.CreateModel(
            name='TaskCheck',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField()),
                ('task', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='checks', to='shop.task')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='task_checks', to=settings.AUTH_USER_MODEL)),
            ],
            options={'unique_together': {('user', 'task', 'day')}},
        ),
        migrations.CreateModel(
            name='DailyPayout',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField()),
                ('amount', models.DecimalField(decimal_places=2, max_digits=10)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='daily_payouts', to=settings.AUTH_USER_MODEL)),
            ],
            options={'unique_together': {('user', 'day')}},
        ),
        migrations.RunPython(set_package_prices, migrations.RunPython.noop),
    ]
