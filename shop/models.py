import secrets
from decimal import Decimal

from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class AccountStatus(models.TextChoices):
    PENDING = 'pending_payment', 'Pending payment'
    REVIEW = 'under_review', 'Under review'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected'


class OrderStatus(models.TextChoices):
    PENDING = 'pending_payment', 'Pending payment'
    REVIEW = 'under_review', 'Under review'
    APPROVED = 'approved', 'Approved'
    PACKED = 'packed', 'Packed'
    DISPATCHED = 'dispatched', 'Dispatched'
    DELIVERED = 'delivered', 'Delivered'
    REJECTED = 'rejected', 'Rejected'


class PaymentStatus(models.TextChoices):
    SUBMITTED = 'submitted', 'Submitted'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected'


class WithdrawalStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected'


class Courier(models.TextChoices):
    TCS = 'tcs', 'TCS'
    LEOPARDS = 'leopards', 'Leopards'
    POSTEX = 'postex', 'PostEx'
    TRAX = 'trax', 'Trax'
    MP = 'mp', 'M&P'
    DAEWOO = 'daewoo', 'Daewoo Fastex'
    POST = 'post', 'Post Office'


class MemberManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError('An email is required.')
        email = self.normalize_email(email).lower()
        user = self.model(email=email, username=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault('is_staff', True)
        extra.setdefault('is_superuser', True)
        extra.setdefault('account_status', AccountStatus.APPROVED)
        if extra.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        return self.create_user(email, password, **extra)


class Product(models.Model):
    name = models.CharField(max_length=40)
    slug = models.SlugField(unique=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    volume_ml = models.PositiveIntegerField()
    notes = models.CharField(max_length=180)
    description = models.TextField()
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    stock_qty = models.PositiveIntegerField(default=0)
    low_stock = models.PositiveIntegerField(default=5)

    class Meta:
        ordering = ['sort_order', 'price']

    def __str__(self):
        return f'{self.name} · {self.volume_ml}ml'


class User(AbstractUser):
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    referral_code = models.CharField(max_length=16, unique=True, blank=True)
    referred_by = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='referrals',
    )
    account_status = models.CharField(
        max_length=20,
        choices=AccountStatus.choices,
        default=AccountStatus.PENDING,
    )
    status_note = models.TextField(blank=True)
    selected_tier = models.ForeignKey(
        Product,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='members',
    )
    notify_orders = models.BooleanField(default=True)
    notify_wallet = models.BooleanField(default=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    seller_rank = models.CharField(max_length=20, default='bronze')
    photo = models.ImageField(upload_to='avatars/', blank=True)
    parcel_tracking_id = models.CharField(max_length=40, blank=True)
    courier = models.CharField(max_length=20, choices=Courier.choices, blank=True)
    parcel_status = models.CharField(max_length=40, blank=True)
    parcel_location = models.CharField(max_length=160, blank=True)
    parcel_checked_at = models.DateTimeField(null=True, blank=True)
    parcel_sync_note = models.CharField(max_length=240, blank=True)
    parcel_confirmed_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []
    objects = MemberManager()

    class Meta:
        verbose_name = 'Member'
        verbose_name_plural = 'Members'
        ordering = ['-date_joined']

    def __str__(self):
        return self.full_name or self.email

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.lower().strip()
        if not self.username:
            self.username = self.email
        if not self.referral_code:
            for _ in range(8):
                code = 'ZS' + secrets.token_hex(3).upper()
                if not User.objects.filter(referral_code=code).exists():
                    self.referral_code = code
                    break
        stamp_approval = False
        if self.account_status == AccountStatus.APPROVED:
            previous = None
            if self.pk:
                previous = User.objects.filter(pk=self.pk).values_list('account_status', flat=True).first()
            if previous != AccountStatus.APPROVED:
                self.approved_at = timezone.now()
                stamp_approval = True
        update_fields = kwargs.get('update_fields')
        if stamp_approval and update_fields is not None and 'approved_at' not in update_fields:
            kwargs['update_fields'] = [*update_fields, 'approved_at']
        super().save(*args, **kwargs)


class CompanySettings(models.Model):
    house_name = models.CharField(max_length=40, default='ZarSar')
    tagline = models.CharField(max_length=80, default='Scent & Network')
    shop_kicker = models.CharField(max_length=40, default='Scent & Network')
    shop_title = models.CharField(max_length=80, default='Two bottles. One house.')
    shop_aside = models.TextField(blank=True)
    shop_lede = models.CharField(max_length=180, default='Please select your preferred perfume tier to continue')
    login_kicker = models.CharField(max_length=40, default='Members')
    login_title = models.CharField(max_length=80, default='Welcome back.')
    login_text = models.TextField(blank=True)
    signup_kicker = models.CharField(max_length=40, default='Membership')
    signup_title = models.CharField(max_length=80, default='Open your account.')
    signup_text = models.TextField(blank=True)
    payment_kicker = models.CharField(max_length=40, default='Verification')
    payment_title = models.CharField(max_length=80, default='Pay the house directly.')
    payment_text = models.TextField(blank=True)
    about_intro = models.TextField(blank=True)
    about_network = models.TextField(blank=True)
    step_transfer = models.CharField(max_length=180, default='Pay the house account and attach the receipt.')
    step_dispatch = models.CharField(max_length=180, default='After verification, the bottle leaves the atelier.')
    bank_name = models.CharField(max_length=120, default='Habib Bank')
    account_number = models.CharField(max_length=60, default='0042-7900154321')
    account_holder = models.CharField(max_length=120, default='ZarSar Scent & Network')
    whatsapp = models.CharField(max_length=20, default='923001234567')
    gmail = models.EmailField(max_length=254, blank=True, default='')
    commission_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('20.00'),
    )
    min_withdraw = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1000.00'))
    postex_token = models.TextField(blank=True)
    tcs_token = models.TextField(blank=True)
    leopards_api_key = models.TextField(blank=True)
    leopards_api_password = models.TextField(blank=True)
    trax_api_key = models.TextField(blank=True)

    class Meta:
        verbose_name = 'House settings'
        verbose_name_plural = 'House settings'

    def __str__(self):
        return self.house_name or 'House settings'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def public_dict(self):
        return {
            'house_name': self.house_name,
            'tagline': self.tagline,
            'shop_kicker': self.shop_kicker,
            'shop_title': self.shop_title,
            'shop_aside': self.shop_aside,
            'shop_lede': self.shop_lede,
            'login_kicker': self.login_kicker,
            'login_title': self.login_title,
            'login_text': self.login_text,
            'signup_kicker': self.signup_kicker,
            'signup_title': self.signup_title,
            'signup_text': self.signup_text,
            'payment_kicker': self.payment_kicker,
            'payment_title': self.payment_title,
            'payment_text': self.payment_text,
            'about_intro': self.about_intro,
            'about_network': self.about_network,
            'step_transfer': self.step_transfer,
            'step_dispatch': self.step_dispatch,
            'bank_name': self.bank_name,
            'account_number': self.account_number,
            'account_holder': self.account_holder,
            'whatsapp': self.whatsapp,
            'gmail': self.gmail,
            'commission_rate': str(self.commission_rate),
            'min_withdraw': str(self.min_withdraw),
        }


class Order(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='orders')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='orders')
    product_name = models.CharField(max_length=40)
    volume_ml = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=OrderStatus.choices, default=OrderStatus.REVIEW)
    tracking_code = models.CharField(max_length=20, unique=True)
    shipping_name = models.CharField(max_length=120, blank=True)
    shipping_phone = models.CharField(max_length=30, blank=True)
    shipping_address = models.TextField(blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    stock_taken = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.tracking_code} · {self.product_name}'


class ParcelEvent(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='parcel_events')
    status = models.CharField(max_length=40)
    detail = models.CharField(max_length=240, blank=True)
    location = models.CharField(max_length=160, blank=True)
    happened_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-happened_at', '-id']

    def __str__(self):
        return f'{self.user} · {self.status}'


class ParcelDelivery(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='parcel_deliveries')
    tracking_id = models.CharField(max_length=40)
    courier = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=40, default='Delivered')
    location = models.CharField(max_length=160, blank=True)
    history = models.JSONField(default=list, blank=True)
    confirmed_at = models.DateTimeField()

    class Meta:
        ordering = ['-confirmed_at']

    def __str__(self):
        return f'{self.tracking_id} · {self.user}'


class Payment(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='payments')
    transaction_id = models.CharField(max_length=80)
    sender_number = models.CharField(max_length=30)
    sender_name = models.CharField(max_length=120)
    screenshot = models.FileField(upload_to='payments/%Y/%m/')
    status = models.CharField(max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.SUBMITTED)
    commission_paid = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.transaction_id} · {self.get_status_display()}'


class Wallet(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='wallet')
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_earned = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_withdrawn = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    reward = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    def __str__(self):
        return f'{self.user} · {self.balance}'


class Withdrawal(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='withdrawals')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    bank_name = models.CharField(max_length=120)
    account_title = models.CharField(max_length=120)
    account_number = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=WithdrawalStatus.choices, default=WithdrawalStatus.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} · {self.amount} · {self.status}'


class Sale(models.Model):
    seller = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sales')
    buyer_name = models.CharField(max_length=120)
    buyer_city = models.CharField(max_length=100, blank=True)
    product_name = models.CharField(max_length=40)
    order_amount = models.DecimalField(max_digits=10, decimal_places=2)
    commission = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.seller} · {self.buyer_name} · {self.commission}'


class Task(models.Model):
    code = models.SlugField(unique=True)
    title = models.CharField(max_length=120)
    detail = models.TextField()
    link = models.URLField(max_length=500, blank=True, default='')
    reward = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        return self.title


class RankReward(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='rank_rewards')
    rank_code = models.CharField(max_length=20)
    rank_label = models.CharField(max_length=40)
    previous_label = models.CharField(max_length=40)
    bonus = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    claimed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'rank_code')
        ordering = ['id']

    def __str__(self):
        return f'{self.user} · {self.rank_label}'


class WalletEntry(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='wallet_entries')
    kind = models.CharField(max_length=20)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    note = models.CharField(max_length=180)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} · {self.kind} · {self.amount}'


class TaskCheck(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='task_checks')
    task = models.ForeignKey('Task', on_delete=models.CASCADE, related_name='checks')
    day = models.DateField()

    class Meta:
        unique_together = ('user', 'task', 'day')


class DailyPayout(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='daily_payouts')
    day = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        unique_together = ('user', 'day')


class UserTask(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='task_progress')
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='progress')
    completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('user', 'task')

    def __str__(self):
        return f'{self.user} · {self.task}'


class ReviewStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected'


class Review(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reviews')
    rating = models.PositiveSmallIntegerField()
    body = models.TextField()
    status = models.CharField(max_length=20, choices=ReviewStatus.choices, default=ReviewStatus.PENDING)
    status_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} · {self.rating}★'


class Certificate(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='certificates')
    holder_name = models.CharField(max_length=120)
    title = models.CharField(max_length=120)
    citation = models.TextField()
    issued_on = models.DateField()
    serial = models.CharField(max_length=32, unique=True)

    class Meta:
        ordering = ['-issued_on']

    def __str__(self):
        return f'{self.serial} · {self.title}'


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=140)
    body = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title
