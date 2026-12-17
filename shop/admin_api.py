from decimal import Decimal, InvalidOperation

from django.db.models import Count, F, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from .models import (
    Certificate,
    CompanySettings,
    Notification,
    Order,
    Payment,
    Product,
    Review,
    Sale,
    Task,
    User,
    UserTask,
    Wallet,
    Withdrawal,
)
from .serializers import ProductSerializer, UserSerializer
from .services import (
    approve_payment,
    approve_withdrawal,
    credit_sale_wallet,
    next_certificate_serial,
    new_tracking,
    notify,
    reject_payment,
    reject_withdrawal,
    set_order_status,
    sync_order_stock,
)
from .tracking import courier_choices, dispatch_row, recent_deliveries, sync_parcel


class StaffOnly(BasePermission):
    message = 'House staff only.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_staff)


def search_q(qs, request, fields):
    q = (request.query_params.get('q') or '').strip()
    status = (request.query_params.get('status') or '').strip()
    if q:
        query = Q()
        for field in fields:
            query |= Q(**{f'{field}__icontains': q})
        qs = qs.filter(query)
    if status:
        names = {field.name for field in qs.model._meta.fields}
        if 'account_status' in names:
            qs = qs.filter(account_status=status)
        elif 'status' in names:
            qs = qs.filter(status=status)
    return qs


def money(value):
    if value is None:
        return '0.00'
    return str(value.quantize(Decimal('0.01')) if isinstance(value, Decimal) else Decimal(str(value)))


class AdminWalletSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    user_id = serializers.IntegerField(source='user.id', read_only=True)

    class Meta:
        model = Wallet
        fields = [
            'id', 'user_id', 'user_email', 'user_name',
            'balance', 'total_earned', 'total_withdrawn', 'reward',
        ]


class AdminMemberSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    wallet = AdminWalletSerializer(read_only=True)
    referred_by_code = serializers.CharField(source='referred_by.referral_code', read_only=True)
    referred_by_name = serializers.CharField(source='referred_by.full_name', read_only=True)
    tier = ProductSerializer(source='selected_tier', read_only=True)
    referral_count = serializers.SerializerMethodField()
    order_count = serializers.SerializerMethodField()

    def get_referral_count(self, obj):
        return getattr(obj, 'referral_count', 0)

    def get_order_count(self, obj):
        return getattr(obj, 'order_count', 0)

    class Meta:
        model = User
        fields = [
            'id', 'full_name', 'email', 'phone', 'address', 'city',
            'referral_code', 'referred_by', 'referred_by_code', 'referred_by_name',
            'account_status', 'status_note', 'selected_tier', 'tier',
            'notify_orders', 'notify_wallet', 'is_active', 'is_staff',
            'date_joined', 'last_login', 'password', 'wallet',
            'referral_count', 'order_count',
        ]
        read_only_fields = ['referral_code', 'date_joined', 'last_login']

    def validate_email(self, value):
        value = value.lower().strip()
        qs = User.objects.filter(email=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('An account with this email already exists.')
        return value

    def create(self, validated):
        password = validated.pop('password', '') or ''
        user = User(**validated)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save()
        Wallet.objects.get_or_create(user=user)
        return user

    def update(self, instance, validated):
        password = validated.pop('password', None)
        previous_status = instance.account_status
        for key, value in validated.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        instance.save()
        Wallet.objects.get_or_create(user=instance)
        if previous_status != instance.account_status:
            labels = dict(User._meta.get_field('account_status').choices)
            notify(
                instance,
                'Account update',
                f'Your house account is now {labels.get(instance.account_status, instance.account_status)}.',
            )
            if instance.account_status == 'approved' and previous_status != 'approved':
                from .services import take_member_bottle
                take_member_bottle(instance)
        return instance


class AdminProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = [
            'id', 'name', 'slug', 'price', 'volume_ml', 'notes',
            'description', 'sort_order', 'is_active', 'stock_qty', 'low_stock',
        ]
        extra_kwargs = {'slug': {'required': False, 'allow_blank': True}}

    def validate_slug(self, value):
        value = slugify(value)
        if not value:
            return value
        qs = Product.objects.filter(slug=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('That slug is already in use.')
        return value

    def create(self, validated):
        if not validated.get('slug'):
            validated['slug'] = slugify(validated['name'])
        return super().create(validated)


class AdminOrderSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    product_slug = serializers.SlugField(source='product.slug', read_only=True)
    payments = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'id', 'user', 'user_email', 'user_name', 'product', 'product_slug',
            'product_name', 'volume_ml', 'amount', 'status', 'status_label',
            'tracking_code', 'shipping_name', 'shipping_phone',
            'shipping_address', 'shipping_city', 'created_at', 'updated_at',
            'payments',
        ]
        read_only_fields = ['tracking_code', 'created_at', 'updated_at']

    def get_payments(self, obj):
        rows = obj.payments.all() if hasattr(obj, 'payments') else []
        return AdminPaymentSerializer(rows, many=True, context=self.context).data

    def create(self, validated):
        product = validated['product']
        user = validated['user']
        validated.setdefault('product_name', product.name)
        validated.setdefault('volume_ml', product.volume_ml)
        validated.setdefault('amount', product.price)
        validated.setdefault('tracking_code', new_tracking())
        validated.setdefault('shipping_name', user.full_name)
        validated.setdefault('shipping_phone', user.phone)
        validated.setdefault('shipping_address', user.address)
        validated.setdefault('shipping_city', user.city)
        order = super().create(validated)
        sync_order_stock(order)
        return order


class AdminPaymentSerializer(serializers.ModelSerializer):
    screenshot_url = serializers.SerializerMethodField()
    order_code = serializers.CharField(source='order.tracking_code', read_only=True)
    member_name = serializers.CharField(source='order.user.full_name', read_only=True)
    member_email = serializers.EmailField(source='order.user.email', read_only=True)
    member_phone = serializers.CharField(source='order.user.phone', read_only=True)
    member_username = serializers.CharField(source='order.user.username', read_only=True)
    upliner_name = serializers.SerializerMethodField()
    upliner_email = serializers.SerializerMethodField()
    upliner_team = serializers.SerializerMethodField()
    amount = serializers.DecimalField(source='order.amount', max_digits=10, decimal_places=2, read_only=True)
    product_name = serializers.CharField(source='order.product_name', read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'order', 'order_code', 'member_name', 'member_email',
            'member_phone', 'member_username',
            'upliner_name', 'upliner_email', 'upliner_team',
            'transaction_id', 'sender_number', 'sender_name', 'screenshot',
            'screenshot_url', 'status', 'commission_paid', 'created_at',
            'amount', 'product_name',
        ]
        extra_kwargs = {'screenshot': {'write_only': True, 'required': False}}

    def get_screenshot_url(self, obj):
        if not obj.screenshot:
            return ''
        request = self.context.get('request')
        url = obj.screenshot.url
        return request.build_absolute_uri(url) if request else url

    def _upliner(self, obj):
        user = getattr(getattr(obj, 'order', None), 'user', None)
        return getattr(user, 'referred_by', None) if user else None

    def get_upliner_name(self, obj):
        upliner = self._upliner(obj)
        return (upliner.full_name or upliner.email) if upliner else ''

    def get_upliner_email(self, obj):
        upliner = self._upliner(obj)
        return upliner.email if upliner else ''

    def get_upliner_team(self, obj):
        upliner = self._upliner(obj)
        if upliner is None:
            return []
        return [
            {'name': member.full_name or member.email, 'email': member.email}
            for member in upliner.referrals.all().order_by('full_name', 'id')
        ]


class AdminWithdrawalSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = Withdrawal
        fields = [
            'id', 'user', 'user_email', 'user_name', 'amount', 'bank_name',
            'account_title', 'account_number', 'status', 'created_at',
        ]
        read_only_fields = ['created_at']


class AdminSaleSerializer(serializers.ModelSerializer):
    seller_email = serializers.EmailField(source='seller.email', read_only=True)
    seller_name = serializers.CharField(source='seller.full_name', read_only=True)

    class Meta:
        model = Sale
        fields = [
            'id', 'seller', 'seller_email', 'seller_name', 'buyer_name',
            'buyer_city', 'product_name', 'order_amount', 'commission', 'created_at',
        ]
        read_only_fields = ['created_at']


class AdminTaskSerializer(serializers.ModelSerializer):
    completions = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = ['id', 'code', 'title', 'detail', 'link', 'reward', 'sort_order', 'is_active', 'completions']
        extra_kwargs = {'code': {'required': False, 'allow_blank': True}}

    def get_completions(self, obj):
        return getattr(obj, 'completions', 0)

    def create(self, validated):
        if not validated.get('code'):
            validated['code'] = slugify(validated['title'])[:40]
        return super().create(validated)


class AdminCertificateSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = Certificate
        fields = [
            'id', 'user', 'user_email', 'user_name', 'holder_name',
            'title', 'citation', 'issued_on', 'serial',
        ]
        extra_kwargs = {
            'serial': {'required': False, 'allow_blank': True},
            'holder_name': {'required': False, 'allow_blank': True},
        }

    def create(self, validated):
        if not validated.get('serial'):
            validated['serial'] = next_certificate_serial()
        if not validated.get('holder_name') and validated.get('user'):
            validated['holder_name'] = validated['user'].full_name or validated['user'].email
        return super().create(validated)


class AdminNotificationSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = Notification
        fields = ['id', 'user', 'user_email', 'user_name', 'title', 'body', 'is_read', 'created_at']
        read_only_fields = ['created_at']


class AdminCompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanySettings
        fields = [
            'house_name', 'tagline',
            'shop_kicker', 'shop_title', 'shop_aside', 'shop_lede',
            'login_kicker', 'login_title', 'login_text',
            'signup_kicker', 'signup_title', 'signup_text',
            'payment_kicker', 'payment_title', 'payment_text',
            'about_intro', 'about_network', 'step_transfer', 'step_dispatch',
            'bank_name', 'account_number', 'account_holder', 'whatsapp', 'gmail',
            'commission_rate', 'min_withdraw',
            'postex_token', 'tcs_token', 'leopards_api_key', 'leopards_api_password', 'trax_api_key',
        ]


class AdminOverviewView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def get(self, request):
        members = User.objects.all()
        orders = Order.objects.all()
        payments = Payment.objects.select_related('order__user')
        withdrawals = Withdrawal.objects.select_related('user')
        wallets = Wallet.objects.all()
        sales = Sale.objects.all()
        ctx = {'request': request}
        today = timezone.localdate()
        approved_today = (
            members.filter(account_status='approved', approved_at__date=today)
            .select_related('selected_tier')
            .order_by('-approved_at')
        )
        return Response({
            'stats': {
                'members': members.count(),
                'approved_members': members.filter(account_status='approved').count(),
                'pending_review': members.filter(account_status='under_review').count(),
                'pending_payment': members.filter(account_status='pending_payment').count(),
                'orders': orders.count(),
                'orders_packing': orders.filter(status__in=['approved', 'packed']).count(),
                'pending_payments': payments.filter(status='submitted').count(),
                'pending_withdrawals': withdrawals.filter(status='pending').count(),
                'revenue': money(orders.exclude(status='rejected').aggregate(total=Sum('amount'))['total']),
                'commission_paid': money(sales.aggregate(total=Sum('commission'))['total']),
                'wallet_float': money(wallets.aggregate(total=Sum('balance'))['total']),
                'products': Product.objects.count(),
                'tasks': Task.objects.filter(is_active=True).count(),
                'approved_today': approved_today.count(),
                'pending_reviews': Review.objects.filter(status='pending').count(),
                'low_stock': Product.objects.filter(is_active=True, stock_qty__lte=F('low_stock')).count(),
            },
            'today_approved': [dispatch_row(user) for user in approved_today],
            'pending_payments': AdminPaymentSerializer(payments.filter(status='submitted')[:12], many=True, context=ctx).data,
            'pending_withdrawals': AdminWithdrawalSerializer(withdrawals.filter(status='pending')[:12], many=True).data,
            'recent_orders': AdminOrderSerializer(orders.select_related('user', 'product')[:8], many=True, context=ctx).data,
            'recent_members': AdminMemberSerializer(
                members.annotate(
                    referral_count=Count('referrals', distinct=True),
                    order_count=Count('orders', distinct=True),
                )[:8],
                many=True,
            ).data,
        })


class AdminLookupsView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def get(self, request):
        members = User.objects.order_by('full_name', 'email').values('id', 'full_name', 'email', 'referral_code', 'account_status')
        products = Product.objects.order_by('sort_order').values('id', 'name', 'slug', 'price', 'volume_ml', 'is_active')
        tasks = Task.objects.order_by('sort_order').values('id', 'title', 'code', 'reward')
        return Response({
            'members': list(members),
            'products': list(products),
            'tasks': list(tasks),
            'account_statuses': [{'value': k, 'label': v} for k, v in User._meta.get_field('account_status').choices],
            'order_statuses': [{'value': k, 'label': v} for k, v in Order._meta.get_field('status').choices],
            'payment_statuses': [{'value': k, 'label': v} for k, v in Payment._meta.get_field('status').choices],
            'withdrawal_statuses': [{'value': k, 'label': v} for k, v in Withdrawal._meta.get_field('status').choices],
            'review_statuses': [{'value': k, 'label': v} for k, v in Review._meta.get_field('status').choices],
        })


class AdminCompanyView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def get(self, request):
        return Response(AdminCompanySerializer(CompanySettings.load()).data)

    def patch(self, request):
        company = CompanySettings.load()
        serializer = AdminCompanySerializer(company, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class CrudView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]
    model = None
    serializer_class = None
    search_fields = []
    select_related = ()
    prefetch_related = ()
    annotate = None

    def queryset(self, request):
        qs = self.model.objects.all()
        if self.select_related:
            qs = qs.select_related(*self.select_related)
        if self.prefetch_related:
            qs = qs.prefetch_related(*self.prefetch_related)
        if self.annotate:
            qs = qs.annotate(**self.annotate())
        return search_q(qs, request, self.search_fields)

    def get(self, request, pk=None):
        if pk:
            obj = get_object_or_404(self.queryset(request), pk=pk)
            return Response(self.serializer_class(obj, context={'request': request}).data)
        rows = self.queryset(request)
        return Response(self.serializer_class(rows, many=True, context={'request': request}).data)

    def post(self, request, pk=None):
        serializer = self.serializer_class(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=201)

    def patch(self, request, pk):
        obj = get_object_or_404(self.model, pk=pk)
        serializer = self.serializer_class(obj, data=request.data, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        obj = get_object_or_404(self.model, pk=pk)
        obj.delete()
        return Response({'ok': True})


class AdminMemberView(CrudView):
    model = User
    serializer_class = AdminMemberSerializer
    search_fields = ['email', 'full_name', 'phone', 'referral_code', 'city']
    select_related = ('selected_tier', 'referred_by', 'wallet')

    def annotate(self):
        return {
            'referral_count': Count('referrals', distinct=True),
            'order_count': Count('orders', distinct=True),
        }

    def delete(self, request, pk):
        obj = get_object_or_404(User, pk=pk)
        if obj.pk == request.user.pk:
            return Response({'detail': 'You cannot delete your own house account.'}, status=400)
        if obj.is_superuser and User.objects.filter(is_superuser=True).count() <= 1:
            return Response({'detail': 'The last superuser cannot be deleted.'}, status=400)
        obj.delete()
        return Response({'ok': True})


class AdminProductView(CrudView):
    model = Product
    serializer_class = AdminProductSerializer
    search_fields = ['name', 'slug', 'notes']


class AdminOrderView(CrudView):
    model = Order
    serializer_class = AdminOrderSerializer
    search_fields = ['tracking_code', 'user__email', 'user__full_name', 'product_name', 'shipping_city']
    select_related = ('user', 'product')
    prefetch_related = ('payments',)

    def patch(self, request, pk):
        obj = get_object_or_404(Order, pk=pk)
        next_status = request.data.get('status')
        payload = {k: v for k, v in request.data.items() if k != 'status'}
        if payload:
            serializer = self.serializer_class(obj, data=payload, partial=True, context={'request': request})
            serializer.is_valid(raise_exception=True)
            serializer.save()
        if next_status and next_status != obj.status:
            obj = set_order_status(pk, next_status)
        obj = Order.objects.select_related('user', 'product').prefetch_related('payments').get(pk=pk)
        return Response(self.serializer_class(obj, context={'request': request}).data)


class AdminPaymentView(CrudView):
    model = Payment
    serializer_class = AdminPaymentSerializer
    search_fields = ['transaction_id', 'sender_name', 'sender_number', 'order__tracking_code', 'order__user__email']
    select_related = ('order__user__referred_by',)
    prefetch_related = ('order__user__referred_by__referrals',)


class AdminPaymentApproveView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        payment = approve_payment(pk)
        if payment is None:
            return Response({'detail': 'This payment is already approved.'}, status=400)
        payment = Payment.objects.select_related('order__user').get(pk=pk)
        return Response(AdminPaymentSerializer(payment, context={'request': request}).data)


class AdminPaymentRejectView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        payment = reject_payment(pk, request.data.get('note') or '')
        payment = Payment.objects.select_related('order__user').get(pk=payment.pk)
        return Response(AdminPaymentSerializer(payment, context={'request': request}).data)


class AdminWithdrawalView(CrudView):
    model = Withdrawal
    serializer_class = AdminWithdrawalSerializer
    search_fields = ['user__email', 'user__full_name', 'bank_name', 'account_title', 'account_number']
    select_related = ('user',)


class AdminWithdrawalApproveView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        item = approve_withdrawal(pk)
        if item is None:
            return Response({'detail': 'Only pending withdrawals can be approved.'}, status=400)
        return Response(AdminWithdrawalSerializer(item).data)


class AdminWithdrawalRejectView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        item = reject_withdrawal(pk)
        if item is None:
            return Response({'detail': 'Only pending withdrawals can be rejected.'}, status=400)
        return Response(AdminWithdrawalSerializer(item).data)


class AdminWalletView(CrudView):
    model = Wallet
    serializer_class = AdminWalletSerializer
    search_fields = ['user__email', 'user__full_name']
    select_related = ('user',)

    def post(self, request, pk=None):
        return Response({'detail': 'Wallets are created with members.'}, status=400)

    def patch(self, request, pk):
        wallet = get_object_or_404(Wallet.objects.select_related('user'), pk=pk)
        note = (request.data.get('note') or '').strip()
        adjust = request.data.get('adjust_balance')
        adjust_reward = request.data.get('adjust_reward')
        with_fields = []
        if adjust not in (None, ''):
            try:
                delta = Decimal(str(adjust)).quantize(Decimal('0.01'))
            except (InvalidOperation, TypeError):
                return Response({'detail': 'Enter a valid balance adjustment.'}, status=400)
            wallet.balance += delta
            if wallet.balance < 0:
                wallet.balance = Decimal('0.00')
            with_fields.append('balance')
            if note:
                notify(wallet.user, 'Pocket update', note)
            else:
                notify(wallet.user, 'Pocket update', f'The house adjusted your current balance by PKR {delta}.')
        if adjust_reward not in (None, ''):
            try:
                delta = Decimal(str(adjust_reward)).quantize(Decimal('0.01'))
            except (InvalidOperation, TypeError):
                return Response({'detail': 'Enter a valid reward adjustment.'}, status=400)
            wallet.reward += delta
            if wallet.reward < 0:
                wallet.reward = Decimal('0.00')
            with_fields.append('reward')
        payload = {k: v for k, v in request.data.items() if k in ('balance', 'total_earned', 'total_withdrawn', 'reward')}
        if payload:
            serializer = self.serializer_class(wallet, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            wallet.refresh_from_db()
        elif with_fields:
            wallet.save(update_fields=with_fields)
        return Response(self.serializer_class(wallet).data)

    def delete(self, request, pk):
        return Response({'detail': 'Wallets stay with the member account.'}, status=400)


class AdminSaleView(CrudView):
    model = Sale
    serializer_class = AdminSaleSerializer
    search_fields = ['seller__email', 'seller__full_name', 'buyer_name', 'buyer_city', 'product_name']
    select_related = ('seller',)

    def post(self, request, pk=None):
        serializer = self.serializer_class(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        sale = serializer.save()
        if str(request.data.get('credit_wallet', True)).lower() not in ('false', '0', 'no'):
            credit_sale_wallet(sale)
            notify(
                sale.seller,
                'Referral sale',
                f'{sale.buyer_name} · {sale.product_name}. PKR {sale.commission} was added to your pocket.',
            )
        return Response(self.serializer_class(sale).data, status=201)


class AdminTaskView(CrudView):
    model = Task
    serializer_class = AdminTaskSerializer
    search_fields = ['title', 'code', 'detail']

    def annotate(self):
        return {'completions': Count('progress', filter=Q(progress__completed=True))}


class AdminCertificateView(CrudView):
    model = Certificate
    serializer_class = AdminCertificateSerializer
    search_fields = ['serial', 'holder_name', 'title', 'user__email']
    select_related = ('user',)


class AdminReviewSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = Review
        fields = [
            'id', 'user', 'user_email', 'user_name', 'rating', 'body',
            'status', 'status_note', 'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']

    def validate_rating(self, value):
        if value < 1 or value > 5:
            raise serializers.ValidationError('Choose a rating from 1 to 5.')
        return value

    def validate_body(self, value):
        value = (value or '').strip()
        if len(value) < 2:
            raise serializers.ValidationError('Write the review.')
        if len(value) > 800:
            raise serializers.ValidationError('Keep the review under 800 characters.')
        return value


class AdminReviewView(CrudView):
    model = Review
    serializer_class = AdminReviewSerializer
    search_fields = ['body', 'user__email', 'user__full_name']
    select_related = ('user',)


class AdminReviewApproveView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        review = get_object_or_404(Review.objects.select_related('user'), pk=pk)
        Review.objects.filter(user=review.user, status='approved').exclude(pk=review.pk).update(
            status='rejected',
            status_note='Replaced by a newer review.',
        )
        review.status = 'approved'
        review.status_note = ''
        review.save(update_fields=['status', 'status_note', 'updated_at'])
        notify(review.user, 'Review published', 'Your house review is now visible to other members.')
        return Response(AdminReviewSerializer(review).data)


class AdminReviewRejectView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        review = get_object_or_404(Review.objects.select_related('user'), pk=pk)
        note = (request.data.get('note') or '').strip()
        review.status = 'rejected'
        review.status_note = note or 'Please write a clearer review and submit again.'
        review.save(update_fields=['status', 'status_note', 'updated_at'])
        notify(review.user, 'Review needs a rewrite', review.status_note)
        return Response(AdminReviewSerializer(review).data)


class AdminInventoryView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def queryset(self):
        sold = Count('orders', filter=Q(orders__stock_taken=True), distinct=True)
        return Product.objects.annotate(sold_count=sold).order_by('sort_order', 'name')

    def row(self, product):
        remaining = product.stock_qty
        if remaining <= 0:
            band = 'out'
        elif remaining <= product.low_stock:
            band = 'low'
        else:
            band = 'ok'
        return {
            'id': product.id,
            'name': product.name,
            'slug': product.slug,
            'volume_ml': product.volume_ml,
            'price': str(product.price),
            'is_active': product.is_active,
            'stock_qty': product.stock_qty,
            'low_stock': product.low_stock,
            'sold_count': getattr(product, 'sold_count', 0),
            'band': band,
        }

    def get(self, request):
        qs = self.queryset()
        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(notes__icontains=q))
        return Response([self.row(product) for product in qs])

    def patch(self, request, pk=None):
        if pk is None:
            return Response({'detail': 'Choose a bottle.'}, status=400)
        product = get_object_or_404(Product, pk=pk)
        payload = {}
        if 'stock_qty' in request.data:
            try:
                qty = int(request.data.get('stock_qty'))
            except (TypeError, ValueError):
                return Response({'detail': 'Enter a valid remaining quantity.'}, status=400)
            if qty < 0:
                return Response({'detail': 'Stock cannot be negative.'}, status=400)
            payload['stock_qty'] = qty
        if 'add_stock' in request.data and request.data.get('add_stock') not in (None, ''):
            try:
                delta = int(request.data.get('add_stock'))
            except (TypeError, ValueError):
                return Response({'detail': 'Enter how many bottles to add.'}, status=400)
            payload['stock_qty'] = max(0, product.stock_qty + delta)
        if 'low_stock' in request.data:
            try:
                payload['low_stock'] = max(0, int(request.data.get('low_stock')))
            except (TypeError, ValueError):
                return Response({'detail': 'Enter a valid low-stock alert.'}, status=400)
        for key, value in payload.items():
            setattr(product, key, value)
        if payload:
            product.save(update_fields=list(payload.keys()))
        product = self.queryset().get(pk=product.pk)
        return Response(self.row(product))


class AdminMemberLoginView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request, pk):
        member = get_object_or_404(User, pk=pk)
        if member.pk == request.user.pk:
            return Response({'detail': 'You are already on this desk.'}, status=400)
        if member.account_status != 'approved':
            return Response({'detail': 'Only approved member accounts can be opened.'}, status=400)
        if not member.is_active:
            return Response({'detail': 'This account is inactive.'}, status=400)
        refresh = RefreshToken.for_user(member)
        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'user': UserSerializer(member).data,
        })


class AdminNotificationView(CrudView):
    model = Notification
    serializer_class = AdminNotificationSerializer
    search_fields = ['title', 'body', 'user__email', 'user__full_name']
    select_related = ('user',)


class AdminBroadcastView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def post(self, request):
        title = (request.data.get('title') or '').strip()
        body = (request.data.get('body') or '').strip()
        audience = (request.data.get('audience') or 'approved').strip()
        if len(title) < 2 or len(body) < 2:
            return Response({'detail': 'Enter a title and a message.'}, status=400)
        members = User.objects.filter(is_active=True)
        if audience == 'approved':
            members = members.filter(account_status='approved')
        elif audience == 'pending':
            members = members.exclude(account_status='approved')
        notes = [Notification(user=user, title=title, body=body) for user in members]
        Notification.objects.bulk_create(notes)
        return Response({'ok': True, 'sent': len(notes)})


class AdminDispatchView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def get(self, request):
        today = timezone.localdate()
        users = (
            User.objects.filter(account_status='approved', approved_at__date=today)
            .select_related('selected_tier')
            .order_by('-approved_at')
        )
        return Response({
            'date': today.isoformat(),
            'couriers': courier_choices(),
            'users': [dispatch_row(user) for user in users],
            'deliveries': recent_deliveries(),
        })

    def post(self, request):
        today = timezone.localdate()
        users = User.objects.filter(
            account_status='approved',
            approved_at__date=today,
        ).exclude(parcel_tracking_id='')
        for user in users:
            sync_parcel(user, force=True)
        users = (
            User.objects.filter(account_status='approved', approved_at__date=today)
            .select_related('selected_tier')
            .order_by('-approved_at')
        )
        return Response({
            'date': today.isoformat(),
            'couriers': courier_choices(),
            'users': [dispatch_row(user) for user in users],
            'deliveries': recent_deliveries(),
        })


class AdminDispatchDetailView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def patch(self, request, pk):
        user = get_object_or_404(User.objects.select_related('selected_tier'), pk=pk)
        if user.account_status != 'approved':
            return Response({'detail': 'Approve the account before adding a tracking ID.'}, status=400)
        tracking = (request.data.get('parcel_tracking_id') or '').strip()
        courier = (request.data.get('courier') or '').strip().lower()
        allowed = {item['value'] for item in courier_choices()}
        if tracking and (len(tracking) < 4 or len(tracking) > 40):
            return Response({'detail': 'Enter the courier tracking ID.'}, status=400)
        if tracking and courier not in allowed:
            return Response({'detail': 'Choose the courier company.'}, status=400)
        previous_id = user.parcel_tracking_id
        user.parcel_tracking_id = tracking
        user.courier = courier if tracking else ''
        if not tracking:
            user.parcel_status = ''
            user.parcel_location = ''
            user.parcel_sync_note = ''
            user.parcel_checked_at = None
            user.save(update_fields=[
                'parcel_tracking_id', 'courier', 'parcel_status', 'parcel_location',
                'parcel_sync_note', 'parcel_checked_at',
            ])
            user.parcel_events.all().delete()
        else:
            if tracking != previous_id:
                user.parcel_status = ''
                user.parcel_location = ''
                user.parcel_sync_note = ''
                user.parcel_checked_at = None
                user.parcel_confirmed_at = None
            user.save(update_fields=[
                'parcel_tracking_id', 'courier', 'parcel_status', 'parcel_location',
                'parcel_sync_note', 'parcel_checked_at', 'parcel_confirmed_at',
            ])
            if tracking != previous_id:
                user.parcel_events.all().delete()
                notify(user, 'Parcel booked', f'Your parcel tracking ID is {tracking}.')
            sync_parcel(user, force=True)
        user.refresh_from_db()
        return Response(dispatch_row(user))


class AdminUserTaskView(APIView):
    permission_classes = [IsAuthenticated, StaffOnly]

    def get(self, request):
        rows = UserTask.objects.select_related('user', 'task').order_by('-id')[:200]
        return Response([
            {
                'id': row.id,
                'user': row.user_id,
                'user_name': row.user.full_name,
                'user_email': row.user.email,
                'task': row.task_id,
                'task_title': row.task.title,
                'completed': row.completed,
                'completed_at': row.completed_at,
            }
            for row in rows
        ])
