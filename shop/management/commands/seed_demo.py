from datetime import datetime
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.utils import timezone

from shop.models import (
    Certificate,
    CompanySettings,
    Notification,
    Order,
    Payment,
    Product,
    Sale,
    Task,
    User,
    UserTask,
    Wallet,
    Withdrawal,
)


def at(year, month, day, hour=15):
    return timezone.make_aware(datetime(year, month, day, hour, 0))


class Command(BaseCommand):
    help = 'Ensure catalog and house admin exist. Use --reset only on a local demo database.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Wipe demo accounts and reload sample orders. Do not run on production.',
        )

    def handle(self, *args, **options):
        if not options['reset']:
            self.ensure_catalog()
            self.ensure_house_admin()
            self.stdout.write(self.style.SUCCESS('Catalog and house admin are in place.'))
            self.stdout.write('Live members, orders, and wallets were not changed.')
            self.stdout.write('Use --reset only on a local/demo database.')
            return
        self.load_demo()

    def apply_house_copy(self, company):
        company.house_name = 'ZarSar'
        company.tagline = 'Scent & Network'
        company.shop_kicker = 'Scent & Network'
        company.shop_title = 'Two bottles. One house.'
        company.shop_aside = (
            'Prime is a bright everyday signature. Royal is deeper, kept for evenings. '
            'Choose a tier, transfer the amount, and the atelier dispatches your bottle after the receipt is verified.'
        )
        company.shop_lede = 'Please select your preferred perfume tier to continue'
        company.login_kicker = 'Members'
        company.login_title = 'Welcome back.'
        company.login_text = 'Your pocket, orders, and shopping link live on the other side of this door.'
        company.signup_kicker = 'Membership'
        company.signup_title = 'Open your account.'
        company.signup_text = (
            'Your details stay with the house. After the transfer is verified, your shopping link, pocket, and certificates unlock.'
        )
        company.payment_kicker = 'Verification'
        company.payment_title = 'Pay the house directly.'
        company.payment_text = (
            'Transfer the exact bottle amount, then send the receipt. We match the transaction before anything is dispatched.'
        )
        company.about_intro = (
            'ZarSar is a perfume house with two bottles. Prime is blended for the day. Royal is blended for the evening.'
        )
        company.about_network = (
            'Members may share a personal shopping link. When someone they invite completes a verified order, a commission is added to their pocket.'
        )
        company.step_transfer = 'Pay the house account and attach the receipt.'
        company.step_dispatch = 'After verification, the bottle leaves the atelier.'
        company.bank_name = 'Habib Bank'
        company.account_number = '0042-7900154321'
        company.account_holder = 'ZarSar Scent & Network'
        company.whatsapp = '923001234567'
        company.commission_rate = Decimal('20.00')
        company.min_withdraw = Decimal('1000.00')
        company.demo_login = True
        company.save()

    def ensure_catalog(self):
        Product.objects.get_or_create(
            slug='prime',
            defaults={
                'name': 'PRIME',
                'price': Decimal('2500.00'),
                'volume_ml': 30,
                'notes': 'Bergamot, jasmine, and a soft musk',
                'description': 'A bright everyday signature. Citrus opens, white florals stay close, and musk leaves a clean trail.',
                'sort_order': 1,
                'is_active': True,
            },
        )
        Product.objects.get_or_create(
            slug='royal',
            defaults={
                'name': 'ROYAL',
                'price': Decimal('6000.00'),
                'volume_ml': 50,
                'notes': 'Saffron, oud, and amber resin',
                'description': 'The house signature. Saffron and oud over a warm amber base, blended for evenings.',
                'sort_order': 2,
                'is_active': True,
            },
        )
        company = CompanySettings.load()
        if not company.about_intro:
            self.apply_house_copy(company)
        Task.objects.get_or_create(
            code='share',
            defaults={
                'title': 'Share your shopping link',
                'detail': 'Send your personal link to someone who would wear the house.',
                'reward': Decimal('500.00'),
                'sort_order': 1,
                'is_active': True,
            },
        )
        Task.objects.get_or_create(
            code='story',
            defaults={
                'title': "Post today's scent note",
                'detail': 'Share Prime or Royal on your WhatsApp status.',
                'reward': Decimal('300.00'),
                'sort_order': 2,
                'is_active': True,
            },
        )
        Task.objects.get_or_create(
            code='profile',
            defaults={
                'title': 'Complete your profile',
                'detail': 'Confirm your city, address, and WhatsApp number.',
                'reward': Decimal('200.00'),
                'sort_order': 3,
                'is_active': True,
            },
        )
        Task.objects.get_or_create(
            code='introduce',
            defaults={
                'title': 'Introduce Royal',
                'detail': 'Tell one Prime wearer about the 50ml Royal bottle.',
                'reward': Decimal('500.00'),
                'sort_order': 4,
                'is_active': True,
            },
        )

    def ensure_house_admin(self):
        if User.objects.filter(is_superuser=True).exists():
            return
        admin_user = User(
            email='admin@zarsar.com',
            username='admin@zarsar.com',
            full_name='House Admin',
            is_staff=True,
            is_superuser=True,
            is_active=True,
            account_status='approved',
        )
        admin_user.set_password('Admin@12345')
        admin_user.save()
        Wallet.objects.get_or_create(user=admin_user)

    def load_demo(self):
        prime, _ = Product.objects.update_or_create(
            slug='prime',
            defaults={
                'name': 'PRIME',
                'price': Decimal('2500.00'),
                'volume_ml': 30,
                'notes': 'Bergamot, jasmine, and a soft musk',
                'description': 'A bright everyday signature. Citrus opens, white florals stay close, and musk leaves a clean trail.',
                'sort_order': 1,
                'is_active': True,
            },
        )
        royal, _ = Product.objects.update_or_create(
            slug='royal',
            defaults={
                'name': 'ROYAL',
                'price': Decimal('6000.00'),
                'volume_ml': 50,
                'notes': 'Saffron, oud, and amber resin',
                'description': 'The house signature. Saffron and oud over a warm amber base, blended for evenings.',
                'sort_order': 2,
                'is_active': True,
            },
        )

        company = CompanySettings.load()
        self.apply_house_copy(company)

        admin_user, _ = User.objects.get_or_create(
            email='admin@zarsar.com',
            defaults={'username': 'admin@zarsar.com', 'full_name': 'House Admin'},
        )
        admin_user.username = 'admin@zarsar.com'
        admin_user.full_name = 'House Admin'
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.is_active = True
        admin_user.account_status = 'approved'
        admin_user.set_password('Admin@12345')
        admin_user.save()

        member, _ = User.objects.get_or_create(
            email='member@zarsar.com',
            defaults={'username': 'member@zarsar.com', 'full_name': 'ZarSar Member'},
        )
        member.username = 'member@zarsar.com'
        member.full_name = 'ZarSar Member'
        member.phone = '03001234567'
        member.address = '18 Mall Road, Lahore'
        member.city = 'Lahore'
        member.referral_code = 'ZSDEMO1'
        member.account_status = 'approved'
        member.status_note = ''
        member.selected_tier = royal
        member.is_active = True
        member.notify_orders = True
        member.notify_wallet = True
        member.set_password('Member@123')
        member.save()

        wallet, _ = Wallet.objects.get_or_create(user=member)
        wallet.balance = Decimal('15500.00')
        wallet.total_earned = Decimal('85000.00')
        wallet.total_withdrawn = Decimal('32500.00')
        wallet.reward = Decimal('5000.00')
        wallet.save()

        Payment.objects.filter(order__user=member).delete()
        Order.objects.filter(user=member).delete()
        Sale.objects.filter(seller=member).delete()
        Withdrawal.objects.filter(user=member).delete()
        Certificate.objects.filter(user=member).delete()
        UserTask.objects.filter(user=member).delete()
        Notification.objects.filter(user=member).delete()

        dispatched = Order.objects.create(
            user=member,
            product=royal,
            product_name='ROYAL',
            volume_ml=50,
            amount=Decimal('6000.00'),
            status='dispatched',
            tracking_code='ZS-261204',
            shipping_name=member.full_name,
            shipping_phone=member.phone,
            shipping_address=member.address,
            shipping_city=member.city,
        )
        delivered = Order.objects.create(
            user=member,
            product=prime,
            product_name='PRIME',
            volume_ml=30,
            amount=Decimal('2500.00'),
            status='delivered',
            tracking_code='ZS-260818',
            shipping_name=member.full_name,
            shipping_phone=member.phone,
            shipping_address=member.address,
            shipping_city=member.city,
        )
        Order.objects.filter(pk=dispatched.pk).update(created_at=at(2026, 12, 4, 11))
        Order.objects.filter(pk=delivered.pk).update(created_at=at(2026, 8, 18, 11))

        withdrawals = [
            (at(2026, 12, 2), Decimal('5000.00')),
            (at(2026, 11, 18), Decimal('5000.00')),
            (at(2026, 10, 21), Decimal('5000.00')),
            (at(2026, 9, 16), Decimal('5000.00')),
            (at(2026, 8, 12), Decimal('5000.00')),
            (at(2026, 7, 9), Decimal('5000.00')),
            (at(2026, 5, 21), Decimal('2500.00')),
        ]
        for when, amount in withdrawals:
            item = Withdrawal.objects.create(
                user=member,
                amount=amount,
                bank_name='Habib Bank',
                account_title='ZarSar Member',
                account_number='03001234567',
                status='approved',
            )
            Withdrawal.objects.filter(pk=item.pk).update(created_at=when)

        sales = [
            ('Hina Shah', 'Karachi', 'ROYAL', Decimal('6000.00'), Decimal('1200.00'), at(2026, 12, 1)),
            ('Bilal Raza', 'Lahore', 'PRIME', Decimal('2500.00'), Decimal('500.00'), at(2026, 11, 20)),
            ('Sara Qureshi', 'Islamabad', 'ROYAL', Decimal('6000.00'), Decimal('1200.00'), at(2026, 11, 3)),
            ('Usman Ali', 'Faisalabad', 'PRIME', Decimal('2500.00'), Decimal('500.00'), at(2026, 10, 14)),
            ('Mariam Khan', 'Multan', 'ROYAL', Decimal('6000.00'), Decimal('1200.00'), at(2026, 9, 28)),
        ]
        for name, city, product_name, order_amount, commission, when in sales:
            row = Sale.objects.create(
                seller=member,
                buyer_name=name,
                buyer_city=city,
                product_name=product_name,
                order_amount=order_amount,
                commission=commission,
            )
            Sale.objects.filter(pk=row.pk).update(created_at=when)

        task_rows = [
            ('share', 'Share your shopping link', 'Send your personal link to someone who would wear the house.', Decimal('500.00'), 1),
            ('story', "Post today's scent note", 'Share Prime or Royal on your WhatsApp status.', Decimal('300.00'), 2),
            ('profile', 'Complete your profile', 'Confirm your city, address, and WhatsApp number.', Decimal('200.00'), 3),
            ('introduce', 'Introduce Royal', 'Tell one Prime wearer about the 50ml Royal bottle.', Decimal('500.00'), 4),
        ]
        tasks = {}
        for code, title, detail, reward, order in task_rows:
            task, _ = Task.objects.update_or_create(
                code=code,
                defaults={
                    'title': title,
                    'detail': detail,
                    'reward': reward,
                    'sort_order': order,
                    'is_active': True,
                },
            )
            tasks[code] = task

        UserTask.objects.create(user=member, task=tasks['share'], completed=True, completed_at=at(2026, 11, 2))
        UserTask.objects.create(user=member, task=tasks['profile'], completed=True, completed_at=at(2026, 10, 12))

        Certificate.objects.create(
            user=member,
            holder_name=member.full_name,
            title='House Member',
            citation='Admitted to ZarSar Scent & Network and trusted with a personal shopping link.',
            issued_on=datetime(2026, 6, 1).date(),
            serial='ZS-CERT-1008',
        )
        Certificate.objects.create(
            user=member,
            holder_name=member.full_name,
            title='Prime Bearer',
            citation='Completed a verified Prime order and introduced the 30ml bottle with care.',
            issued_on=datetime(2026, 8, 18).date(),
            serial='ZS-CERT-1044',
        )
        Certificate.objects.create(
            user=member,
            holder_name=member.full_name,
            title='Royal Atelier',
            citation='Carried the 50ml Royal signature and recorded verified referral sales for the house.',
            issued_on=datetime(2026, 11, 12).date(),
            serial='ZS-CERT-1180',
        )

        Notification.objects.create(
            user=member,
            title='Royal is on the way',
            body='Order ZS-261204 has been handed to the courier.',
            is_read=False,
        )
        note = Notification.objects.create(
            user=member,
            title='Pocket updated',
            body='A verified referral sale was added to your earnings.',
            is_read=True,
        )
        Notification.objects.filter(pk=note.pk).update(created_at=at(2026, 12, 1, 16))

        pending, _ = User.objects.get_or_create(
            email='pending@zarsar.com',
            defaults={'username': 'pending@zarsar.com', 'full_name': 'Ayesha Noor'},
        )
        pending.username = 'pending@zarsar.com'
        pending.full_name = 'Ayesha Noor'
        pending.phone = '03019876543'
        pending.address = '12 Clifton, Karachi'
        pending.city = 'Karachi'
        pending.account_status = 'under_review'
        pending.selected_tier = royal
        pending.referred_by = member
        pending.is_active = True
        pending.set_password('Pending@123')
        pending.save()
        Wallet.objects.get_or_create(user=pending)
        Payment.objects.filter(order__user=pending).delete()
        Order.objects.filter(user=pending).delete()
        waiting = Order.objects.create(
            user=pending,
            product=royal,
            product_name='ROYAL',
            volume_ml=50,
            amount=Decimal('6000.00'),
            status='under_review',
            tracking_code='ZS-WAIT01',
            shipping_name=pending.full_name,
            shipping_phone=pending.phone,
            shipping_address=pending.address,
            shipping_city=pending.city,
        )
        receipt = Payment.objects.create(
            order=waiting,
            transaction_id='HBL-884210',
            sender_number='03019876543',
            sender_name='Ayesha Noor',
            status='submitted',
        )
        png = bytes.fromhex(
            '89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489'
            '0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082'
        )
        receipt.screenshot.save('seed-receipt.png', ContentFile(png), save=True)

        hold = Withdrawal.objects.create(
            user=member,
            amount=Decimal('1000.00'),
            bank_name='Habib Bank',
            account_title='ZarSar Member',
            account_number='03001234567',
            status='pending',
        )
        Withdrawal.objects.filter(pk=hold.pk).update(created_at=at(2026, 12, 9, 10))
        wallet.balance = Decimal('14500.00')
        wallet.save(update_fields=['balance'])

        extras = [
            ('hina@zarsar.com', 'Hina Shah', 'Karachi', '03011112222', royal, Decimal('2400.00')),
            ('bilal@zarsar.com', 'Bilal Raza', 'Lahore', '03013334444', prime, Decimal('500.00')),
        ]
        for email, name, city, phone, bottle, pocket in extras:
            guest, created = User.objects.get_or_create(
                email=email,
                defaults={'username': email, 'full_name': name},
            )
            guest.username = email
            guest.full_name = name
            guest.phone = phone
            guest.city = city
            guest.address = f'{city} atelier desk'
            guest.account_status = 'approved'
            guest.selected_tier = bottle
            guest.referred_by = member
            guest.is_active = True
            guest.set_password('Member@123')
            guest.save()
            purse, _ = Wallet.objects.get_or_create(user=guest)
            purse.balance = pocket
            purse.total_earned = pocket
            purse.save()

        self.stdout.write(self.style.SUCCESS('ZarSar demo data is ready.'))
        self.stdout.write('Member desk  member@zarsar.com  /  Member@123')
        self.stdout.write('House admin   admin@zarsar.com   /  Admin@12345')
