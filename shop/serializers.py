import re

from rest_framework import serializers

from .models import (
    Certificate,
    Notification,
    Order,
    Product,
    Review,
    Sale,
    User,
    Wallet,
    Withdrawal,
)


def clean_phone(value):
    raw = (value or '').strip()
    digits = re.sub(r'\D', '', raw)
    if len(digits) < 10 or len(digits) > 15:
        raise serializers.ValidationError('Enter a valid mobile number.')
    return raw


def build_steps(order):
    if order.status == 'rejected':
        return [{
            'title': 'Payment declined',
            'detail': 'The house could not verify this transfer. Submit a clearer receipt to continue.',
            'state': 'rejected',
        }]
    ranks = {
        'pending_payment': 0,
        'under_review': 2,
        'approved': 3,
        'packed': 4,
        'dispatched': 5,
        'delivered': 6,
    }
    current = ranks.get(order.status, 0)
    labels = [
        (0, 'Order placed', 'Your bottle has been requested.'),
        (1, 'Payment submitted', 'Transfer details are with the house.'),
        (2, 'Under review', 'We are matching your receipt with the bank.'),
        (3, 'Approved', 'Payment is verified.'),
        (4, 'Packed', 'The bottle is being prepared at the atelier.'),
        (5, 'Dispatched', 'Your order is with the courier.'),
        (6, 'Delivered', 'Delivered to your address.'),
    ]
    steps = []
    for rank, title, detail in labels:
        if rank < current:
            state = 'done'
        elif rank == current:
            state = 'current'
        else:
            state = 'upcoming'
        steps.append({'title': title, 'detail': detail, 'state': state})
    return steps


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ['id', 'name', 'slug', 'price', 'volume_ml', 'notes', 'description']


class UserSerializer(serializers.ModelSerializer):
    tier = ProductSerializer(source='selected_tier', read_only=True)
    unread_count = serializers.SerializerMethodField()
    rank = serializers.SerializerMethodField()
    pending_gift = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'full_name', 'email', 'phone', 'address', 'city',
            'referral_code', 'account_status', 'status_note',
            'notify_orders', 'notify_wallet', 'tier', 'unread_count',
            'is_staff', 'seller_rank', 'rank', 'pending_gift', 'photo',
        ]

    def get_unread_count(self, obj):
        return obj.notifications.filter(is_read=False).count()

    def get_rank(self, obj):
        from .ranks import rank_progress
        return rank_progress(obj)

    def get_pending_gift(self, obj):
        from .ranks import pending_gift
        return pending_gift(obj)

    def get_photo(self, obj):
        if not obj.photo:
            return ''
        return obj.photo.url


class UpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['full_name', 'phone', 'address', 'city', 'notify_orders', 'notify_wallet']

    def validate_full_name(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError('Please enter your name.')
        return value

    def validate_phone(self, value):
        return clean_phone(value)

    def validate_city(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError('Enter your city.')
        return value

    def validate_address(self, value):
        value = value.strip()
        if len(value) < 4:
            raise serializers.ValidationError('Enter your address.')
        return value


class RegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=120)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    confirm_password = serializers.CharField(write_only=True)
    address = serializers.CharField()
    city = serializers.CharField(max_length=100)
    phone = serializers.CharField(max_length=30)
    referral_code = serializers.CharField(required=False, allow_blank=True)
    tier_slug = serializers.SlugField()

    def validate_full_name(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError('Please enter your name.')
        return value

    def validate_email(self, value):
        value = value.lower().strip()
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError('An account with this email already exists.')
        return value

    def validate_phone(self, value):
        return clean_phone(value)

    def validate_referral_code(self, value):
        value = (value or '').strip().upper()
        if value and not User.objects.filter(referral_code=value).exists():
            raise serializers.ValidationError('That invitation code was not found.')
        return value

    def validate_city(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError('Enter your city.')
        return value

    def validate_address(self, value):
        value = value.strip()
        if len(value) < 4:
            raise serializers.ValidationError('Enter your address.')
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        if not Product.objects.filter(slug=attrs['tier_slug'], is_active=True).exists():
            raise serializers.ValidationError({'tier_slug': 'Please select a perfume tier.'})
        return attrs

    def create(self, validated):
        validated.pop('confirm_password')
        tier = Product.objects.get(slug=validated.pop('tier_slug'), is_active=True)
        ref_code = validated.pop('referral_code', '').strip().upper()
        referrer = None
        if ref_code:
            referrer = User.objects.filter(referral_code=ref_code).first()
        password = validated.pop('password')
        user = User(
            email=validated['email'],
            full_name=validated['full_name'],
            phone=validated['phone'],
            address=validated['address'],
            city=validated['city'],
            username=validated['email'],
            selected_tier=tier,
            referred_by=referrer,
        )
        user.set_password(password)
        user.save()
        Wallet.objects.create(user=user)
        return user


class OrderSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    steps = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'id', 'tracking_code', 'product_name', 'volume_ml', 'amount',
            'status', 'status_label', 'shipping_name', 'shipping_phone',
            'shipping_address', 'shipping_city', 'created_at', 'steps',
        ]

    def get_steps(self, obj):
        return build_steps(obj)


class PaymentInputSerializer(serializers.Serializer):
    transaction_id = serializers.CharField(max_length=80)
    sender_number = serializers.CharField(max_length=30)
    sender_name = serializers.CharField(max_length=120)
    screenshot = serializers.FileField()

    def validate_transaction_id(self, value):
        value = value.strip()
        if len(value) < 4:
            raise serializers.ValidationError('Enter the transaction ID from your receipt.')
        from .models import Payment
        if Payment.objects.filter(transaction_id__iexact=value).exists():
            raise serializers.ValidationError('This transaction ID has already been submitted.')
        return value

    def validate_sender_name(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError('Enter the sender name.')
        return value

    def validate_sender_number(self, value):
        return clean_phone(value)

    def validate_screenshot(self, file):
        if file.size > 5 * 1024 * 1024:
            raise serializers.ValidationError('Screenshot must be under 5MB.')
        allowed = {'image/jpeg', 'image/jpg', 'image/pjpeg', 'image/png', 'image/webp'}
        if getattr(file, 'content_type', '') not in allowed:
            raise serializers.ValidationError('Attach a JPG, PNG, or WEBP screenshot.')
        return file


class WithdrawalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Withdrawal
        fields = ['id', 'amount', 'status', 'bank_name', 'account_title', 'account_number', 'created_at']


class SaleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sale
        fields = ['id', 'buyer_name', 'buyer_city', 'product_name', 'order_amount', 'commission', 'created_at']


class CertificateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Certificate
        fields = ['id', 'holder_name', 'title', 'citation', 'issued_on', 'serial']


class PublicReviewSerializer(serializers.ModelSerializer):
    member_name = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    city = serializers.CharField(source='user.city', read_only=True)

    class Meta:
        model = Review
        fields = ['id', 'member_name', 'photo', 'city', 'rating', 'body', 'created_at']

    def get_photo(self, obj):
        if not obj.user.photo:
            return ''
        return obj.user.photo.url

    def get_member_name(self, obj):
        name = (obj.user.full_name or '').strip()
        if name:
            parts = name.split()
            return parts[0] if len(parts) == 1 else f'{parts[0]} {parts[-1][:1]}.'
        return 'Member'


class MemberReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = ['id', 'rating', 'body', 'status', 'status_note', 'created_at', 'updated_at']
        read_only_fields = ['status', 'status_note', 'created_at', 'updated_at']

    def validate_rating(self, value):
        if value < 1 or value > 5:
            raise serializers.ValidationError('Choose a rating from 1 to 5.')
        return value

    def validate_body(self, value):
        value = (value or '').strip()
        if len(value) < 12:
            raise serializers.ValidationError('Write a short review of at least a sentence.')
        if len(value) > 800:
            raise serializers.ValidationError('Keep the review under 800 characters.')
        return value


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ['id', 'title', 'body', 'is_read', 'created_at']
