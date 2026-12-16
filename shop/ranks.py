from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import DailyPayout, RankReward, Sale, TaskCheck, Wallet, WalletEntry

# ZarSar Prime: one combined daily payout for all tasks, not per task.
# Task period stays 30 days at every rank. Package price stays Rs 3,000.
# Platinum was not in the Prime list; it sits between Emerald 65 and Diamond 150.
PRIME_DAILY = {
    'bronze': Decimal('10'),
    'silver': Decimal('15'),
    'gold': Decimal('27'),
    'ruby': Decimal('37'),
    'sapphire': Decimal('40'),
    'emerald': Decimal('65'),
    'platinum': Decimal('100'),
    'diamond': Decimal('150'),
    'royal_seller': Decimal('400'),
    'ambassador': Decimal('1000'),
}
PRIME_TASK_DAYS = 30

RANKS = (
    ('bronze', 'Bronze Seller', 0, Decimal('0')),
    ('silver', 'Silver Seller', 3, Decimal('300')),
    ('gold', 'Gold Seller', 10, Decimal('500')),
    ('ruby', 'Ruby Seller', 25, Decimal('700')),
    ('sapphire', 'Sapphire Seller', 50, Decimal('1000')),
    ('emerald', 'Emerald Seller', 150, Decimal('3000')),
    ('platinum', 'Platinum Seller', 300, Decimal('5000')),
    ('diamond', 'Diamond Seller', 500, Decimal('15000')),
    ('royal_seller', 'Royal Seller', 800, Decimal('50000')),
    ('ambassador', 'ZarSar Ambassador', 1000, Decimal('100000')),
)

RANK_BY_CODE = {row[0]: row for row in RANKS}


def rank_row(code):
    return RANK_BY_CODE.get(code or 'bronze', RANKS[0])


def rank_label(code):
    return rank_row(code)[1]


def verified_sales(user):
    return Sale.objects.filter(seller=user).count()


def is_royal(user):
    tier = getattr(user, 'selected_tier', None)
    slug = (getattr(tier, 'slug', '') or '').lower()
    name = (getattr(tier, 'name', '') or '').lower()
    return 'royal' in slug or 'royal' in name


def daily_task_amount(user):
    if is_royal(user):
        return Decimal('10')
    return PRIME_DAILY.get(user.seller_rank or 'bronze', PRIME_DAILY['bronze'])


def task_limit_days(user):
    return PRIME_TASK_DAYS


def task_window(user):
    if not user.approved_at:
        return False, 0
    start = timezone.localdate(user.approved_at)
    today = timezone.localdate()
    last = start + timedelta(days=task_limit_days(user) - 1)
    if today > last:
        return False, 0
    return True, (last - today).days + 1


def joining_amount(order):
    slug = ''
    if order.product_id and getattr(order, 'product', None):
        slug = (order.product.slug or '').lower()
    name = (order.product_name or '').lower()
    if 'royal' in slug or 'royal' in name:
        return Decimal('100')
    if 'prime' in slug or 'prime' in name:
        return Decimal('50')
    return Decimal('0')


def next_withdrawal_amount(user):
    taken = user.withdrawals.filter(status__in=('pending', 'approved')).count()
    return Decimal('30') if taken < 2 else Decimal('500')


def _credit(user, amount, kind, note):
    wallet, _ = Wallet.objects.get_or_create(user=user)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    wallet.balance += amount
    wallet.total_earned += amount
    wallet.save(update_fields=['balance', 'total_earned'])
    WalletEntry.objects.create(user=user, kind=kind, amount=amount, note=note)
    return wallet


@transaction.atomic
def sync_seller_rank(user):
    from .models import User
    user = User.objects.select_for_update().get(pk=user.pk)
    count = verified_sales(user)
    reached = [row for row in RANKS if count >= row[2]]
    current = reached[-1]
    if user.seller_rank != current[0]:
        user.seller_rank = current[0]
        user.save(update_fields=['seller_rank'])
    previous = RANKS[0]
    for row in reached:
        if row[3] <= 0:
            previous = row
            continue
        RankReward.objects.get_or_create(
            user=user,
            rank_code=row[0],
            defaults={
                'rank_label': row[1],
                'previous_label': previous[1],
                'bonus': row[3],
            },
        )
        previous = row
    return user


@transaction.atomic
def credit_joining_bonus(user, order):
    amount = joining_amount(order)
    if amount <= 0:
        return
    if WalletEntry.objects.filter(user=user, kind='joining').exists():
        return
    _credit(user, amount, 'joining', f'Joining bonus for {order.product_name}')


@transaction.atomic
def claim_rank_reward(user):
    reward = (
        RankReward.objects.select_for_update()
        .filter(user=user, claimed_at__isnull=True)
        .order_by('id')
        .first()
    )
    if reward is None:
        return None
    if reward.bonus > 0:
        _credit(user, reward.bonus, 'rank', f'{reward.rank_label} bonus')
    reward.claimed_at = timezone.now()
    reward.save(update_fields=['claimed_at'])
    return reward


def pending_gift(user):
    reward = RankReward.objects.filter(user=user, claimed_at__isnull=True).order_by('id').first()
    if reward is None:
        return None
    return {
        'id': reward.id,
        'previous_label': reward.previous_label,
        'rank_label': reward.rank_label,
        'bonus': str(reward.bonus),
    }


def rank_progress(user):
    count = verified_sales(user)
    current = rank_row(user.seller_rank or 'bronze')
    nxt = None
    for row in RANKS:
        if row[2] > count:
            nxt = {
                'code': row[0],
                'label': row[1],
                'sales': row[2],
                'bonus': str(row[3]),
                'remaining': row[2] - count,
            }
            break
    return {
        'code': current[0],
        'label': current[1],
        'sales': count,
        'next': nxt,
    }


def pay_daily_if_complete(user, today):
    from .models import Task
    task_ids = list(Task.objects.filter(is_active=True).values_list('id', flat=True))
    if not task_ids:
        return False
    done = TaskCheck.objects.filter(user=user, day=today, task_id__in=task_ids).count()
    if done < len(task_ids):
        return False
    if DailyPayout.objects.filter(user=user, day=today).exists():
        return False
    amount = daily_task_amount(user)
    DailyPayout.objects.create(user=user, day=today, amount=amount)
    _credit(user, amount, 'task', f'Daily tasks · {today.isoformat()}')
    return True
