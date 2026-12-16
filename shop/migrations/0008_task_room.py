from decimal import Decimal

from django.db import migrations


def task_room(apps, schema_editor):
    Task = apps.get_model('shop', 'Task')
    Task.objects.exclude(code__in=['youtube', 'facebook', 'snapchat', 'tiktok']).update(is_active=False)
    room = [
        ('youtube', 'Like on YouTube', 'Like today’s ZarSar video.', 1),
        ('facebook', 'Like on Facebook', 'Like today’s ZarSar post.', 2),
        ('snapchat', 'Like on Snapchat', 'Like today’s ZarSar story.', 3),
        ('tiktok', 'Like on TikTok', 'Like today’s ZarSar clip.', 4),
    ]
    for code, title, detail, order in room:
        Task.objects.update_or_create(
            code=code,
            defaults={
                'title': title,
                'detail': detail,
                'reward': Decimal('0.00'),
                'sort_order': order,
                'is_active': True,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('shop', '0007_ranks_rewards'),
    ]

    operations = [
        migrations.RunPython(task_room, migrations.RunPython.noop),
    ]
