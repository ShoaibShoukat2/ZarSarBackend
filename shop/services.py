import secrets
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import (
    Certificate,
    CompanySettings,
    Notification,
    Order,
    Payment,
    Product,
    Sale,
    User,
    Wallet,
    Withdrawal,
)

SOLD_STATUSES = {'approved', 'packed', 'dispatched', 'delivered'}


def new_tracking():
    for _ in range(8):
        code = 'ZS-' + secrets.token_hex(3).upper()
        if not Order.objects.filter(tracking_code=code).exists():
            return code
    return 'ZS-' + secrets.token_hex(4).upper()

PAYMENT_REJECT_NOTE = (
    'We could not match this transfer. Please send a clearer screenshot or contact the house on WhatsApp.'
)


def notify(user, title, body):
    if getattr(user, 'pk', None):
        Notification.objects.create(user=user, title=title, body=body)
    else:
        Notification.objects.create(user_id=user, title=title, body=body)


def credit_referrer(order, user, payment):
    referrer_id = user.referred_by_id
    if not referrer_id or referrer_id == user.id or payment.commission_paid:
        return Decimal('0.00')
    rate = CompanySettings.load().commission_rate
    commission = (order.amount * rate / Decimal('100')).quantize(Decimal('0.01'))
    Sale.objects.create(
        seller_id=referrer_id,
        buyer_name=user.full_name or user.email,
        buyer_city=user.city,
        product_name=order.product_name,
        order_amount=order.amount,
        commission=commission,
    )
    wallet, _ = Wallet.objects.get_or_create(user_id=referrer_id)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    wallet.balance += commission
    wallet.total_earned += commission
    wallet.save(update_fields=['balance', 'total_earned'])
    payment.commission_paid = True
    notify(
        referrer_id,
        'Referral sale',
        (
            f'{user.full_name or user.email} completed a verified {order.product_name} order. '
            f'PKR {commission} was added to your pocket.'
        ),
    )
    from .ranks import sync_seller_rank
    sync_seller_rank(User.objects.get(pk=referrer_id))
    return commission


@transaction.atomic
def approve_payment(payment_id):
    payment = (
        Payment.objects.select_for_update()
        .select_related('order__user')
        .get(pk=payment_id)
    )
    if payment.status == 'approved':
        return None
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    user = User.objects.select_for_update().get(pk=order.user_id)
    payment.status = 'approved'
    if order.status in ('under_review', 'pending_payment', 'rejected'):
        order.status = 'approved'
        order.save()
    if user.account_status != 'approved':
        user.account_status = 'approved'
        user.status_note = ''
        user.save()
    notify(user, 'Account approved', 'Your payment is verified. Your order will move into packing shortly.')
    from .ranks import credit_joining_bonus, sync_seller_rank
    credit_joining_bonus(user, order)
    credit_referrer(order, user, payment)
    payment.save()
    sync_order_stock(order)
    return payment


@transaction.atomic
def reject_payment(payment_id, note=''):
    payment = Payment.objects.select_for_update().select_related('order__user').get(pk=payment_id)
    body = (note or '').strip() or PAYMENT_REJECT_NOTE
    payment.status = 'rejected'
    payment.save(update_fields=['status'])
    order = payment.order
    order.status = 'rejected'
    order.save()
    sync_order_stock(order)
    user = order.user
    if user.account_status != 'approved':
        user.account_status = 'rejected'
        user.status_note = body
        user.save()
    notify(user, 'Payment needs attention', body)
    return payment


@transaction.atomic
def set_order_status(order_id, status):
    order = Order.objects.select_for_update().select_related('user').get(pk=order_id)
    if order.status == status:
        return order
    order.status = status
    order.save()
    sync_order_stock(order)
    notify(
        order.user,
        'Order update',
        f'Your {order.product_name} order {order.tracking_code} is now {order.get_status_display()}.',
    )
    return order


@transaction.atomic
def approve_withdrawal(item_id):
    item = Withdrawal.objects.select_for_update().select_related('user').get(pk=item_id)
    if item.status != 'pending':
        return None
    wallet, _ = Wallet.objects.get_or_create(user=item.user)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    wallet.total_withdrawn += item.amount
    wallet.save(update_fields=['total_withdrawn'])
    item.status = 'approved'
    item.save(update_fields=['status'])
    notify(item.user, 'Withdrawal approved', f'PKR {item.amount} is on the way to {item.bank_name}.')
    return item


@transaction.atomic
def reject_withdrawal(item_id):
    item = Withdrawal.objects.select_for_update().select_related('user').get(pk=item_id)
    if item.status != 'pending':
        return None
    wallet, _ = Wallet.objects.get_or_create(user=item.user)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    wallet.balance += item.amount
    wallet.save(update_fields=['balance'])
    item.status = 'rejected'
    item.save(update_fields=['status'])
    notify(item.user, 'Withdrawal returned', f'PKR {item.amount} was returned to your current balance.')
    return item


@transaction.atomic
def credit_sale_wallet(sale, previous=None):
    wallet, _ = Wallet.objects.get_or_create(user_id=sale.seller_id)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    if previous:
        wallet.balance -= previous
        wallet.total_earned -= previous
    wallet.balance += sale.commission
    wallet.total_earned += sale.commission
    if wallet.balance < 0:
        wallet.balance = Decimal('0.00')
    if wallet.total_earned < 0:
        wallet.total_earned = Decimal('0.00')
    wallet.save(update_fields=['balance', 'total_earned'])


@transaction.atomic
def take_member_bottle(user):
    """Remove one bottle when a member is approved. A later approval does not take it again."""
    orders = list(Order.objects.select_for_update().filter(user=user).order_by('-created_at'))
    order = next((item for item in orders if not item.stock_taken), None)
    if order is None and orders:
        return
    product_id = order.product_id if order is not None else user.selected_tier_id
    product = Product.objects.select_for_update().filter(pk=product_id).first() if product_id else None
    if product is not None and product.stock_qty > 0:
        product.stock_qty -= 1
        product.save(update_fields=['stock_qty'])
    if order is not None:
        order.stock_taken = True
        order.save(update_fields=['stock_taken'])


def sync_order_stock(order):
    product = Product.objects.select_for_update().filter(pk=order.product_id).first()
    if product is None:
        return order
    sold = order.status in SOLD_STATUSES
    if sold and not order.stock_taken:
        if product.stock_qty > 0:
            product.stock_qty -= 1
            product.save(update_fields=['stock_qty'])
        order.stock_taken = True
        order.save(update_fields=['stock_taken'])
    elif not sold and order.stock_taken:
        product.stock_qty += 1
        product.save(update_fields=['stock_qty'])
        order.stock_taken = False
        order.save(update_fields=['stock_taken'])
    return order


def next_certificate_serial():
    stamp = timezone.now().strftime('%y%m%d')
    count = Certificate.objects.filter(serial__startswith=f'ZS-CERT-{stamp}').count() + 1
    return f'ZS-CERT-{stamp}{count:02d}'
