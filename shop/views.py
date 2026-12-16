from decimal import Decimal, InvalidOperation

from django.contrib.auth import authenticate
from django.db import transaction
from django.utils import timezone
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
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
    TaskCheck,
    User,
    UserTask,
    Wallet,
    Withdrawal,
)
from .serializers import (
    CertificateSerializer,
    MemberReviewSerializer,
    NotificationSerializer,
    OrderSerializer,
    PaymentInputSerializer,
    ProductSerializer,
    PublicReviewSerializer,
    RegisterSerializer,
    SaleSerializer,
    UpdateSerializer,
    UserSerializer,
    WithdrawalSerializer,
)
from .ranks import (
    claim_rank_reward,
    daily_task_amount,
    next_withdrawal_amount,
    pay_daily_if_complete,
    rank_label,
    sync_seller_rank,
    task_window,
)
from .services import new_tracking

def min_withdraw():
    return CompanySettings.load().min_withdraw


class ApprovedOnly(BasePermission):
    message = 'Your account is not approved yet.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.account_status == 'approved')


def token_payload(user):
    refresh = RefreshToken.for_user(user)
    return {
        'access': str(refresh.access_token),
        'refresh': str(refresh),
        'user': UserSerializer(user).data,
    }


def wallet_payload(user):
    wallet, _ = Wallet.objects.get_or_create(user=user)
    withdrawals = user.withdrawals.all()
    entries = user.wallet_entries.all()[:30]
    step = next_withdrawal_amount(user)
    return {
        'balance': str(wallet.balance),
        'total_earned': str(wallet.total_earned),
        'total_withdrawn': str(wallet.total_withdrawn),
        'reward': str(wallet.reward),
        'next_withdrawal': str(step),
        'withdrawals': WithdrawalSerializer(withdrawals, many=True).data,
        'entries': [
            {'id': row.id, 'kind': row.kind, 'amount': str(row.amount), 'note': row.note, 'created_at': row.created_at}
            for row in entries
        ],
    }


def task_payload(user):
    from .models import TaskCheck
    today = timezone.localdate()
    open_period, days_left = task_window(user)
    done_ids = set(TaskCheck.objects.filter(user=user, day=today).values_list('task_id', flat=True))
    tasks = Task.objects.filter(is_active=True)
    payload = []
    for task in tasks:
        payload.append({
            'id': task.id,
            'code': task.code,
            'title': task.title,
            'detail': task.detail,
            'completed': task.id in done_ids,
        })
    paid = user.daily_payouts.filter(day=today).exists()
    return {
        'tasks': payload,
        'daily_amount': str(daily_task_amount(user)),
        'days_left': days_left,
        'open': open_period,
        'paid_today': paid,
        'rank_label': rank_label(user.seller_rank),
    }


class HealthView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({'ok': True, 'house': 'ZarSar'})


class ProductListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        products = Product.objects.filter(is_active=True)
        return Response(ProductSerializer(products, many=True).data)


class CompanyView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        company = CompanySettings.load()
        return Response(company.public_dict())


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(token_payload(user), status=201)


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        email = (request.data.get('email') or '').strip().lower()
        password = request.data.get('password') or ''
        user = authenticate(request, email=email, password=password)
        if user is None:
            return Response({'detail': 'Email or password is incorrect.'}, status=400)
        sync_seller_rank(user)
        user.refresh_from_db()
        return Response(token_payload(user))


class PhotoView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        photo = request.FILES.get('photo')
        if photo is None:
            return Response({'detail': 'Choose a photo.'}, status=400)
        if photo.size > 5 * 1024 * 1024:
            return Response({'detail': 'Photo must be under 5MB.'}, status=400)
        allowed = {'image/jpeg', 'image/jpg', 'image/pjpeg', 'image/png', 'image/webp'}
        if getattr(photo, 'content_type', '') not in allowed:
            return Response({'detail': 'Use a JPG, PNG, or WEBP photo.'}, status=400)
        user = request.user
        if user.photo:
            user.photo.delete(save=False)
        user.photo = photo
        user.save(update_fields=['photo'])
        return Response(UserSerializer(user).data)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        sync_seller_rank(request.user)
        request.user.refresh_from_db()
        return Response(UserSerializer(request.user).data)

    def patch(self, request):
        serializer = UpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(UserSerializer(request.user).data)


class PasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        old = request.data.get('old_password') or ''
        new = request.data.get('new_password') or ''
        confirm = request.data.get('confirm_password') or ''
        if not user.check_password(old):
            return Response({'old_password': ['Current password is incorrect.']}, status=400)
        if new != confirm:
            return Response({'confirm_password': ['Passwords do not match.']}, status=400)
        if not new:
            return Response({'new_password': ['Enter a password.']}, status=400)
        user.set_password(new)
        user.save(update_fields=['password'])
        return Response({'detail': 'Password updated.'})


class PaymentCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = PaymentInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        tier_slug = (request.data.get('tier_slug') or '').strip()
        product = Product.objects.filter(slug=tier_slug, is_active=True).first() if tier_slug else None
        if product is None and request.user.selected_tier_id:
            product = request.user.selected_tier
        if product is None:
            return Response({'detail': 'Select a perfume tier first.'}, status=400)

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if user.account_status == 'approved':
                order = None
            else:
                order = (
                    Order.objects.filter(user=user, status__in=['pending_payment', 'under_review'])
                    .order_by('-id')
                    .first()
                )
            if order is None:
                order = Order.objects.create(
                    user=user,
                    product=product,
                    product_name=product.name,
                    volume_ml=product.volume_ml,
                    amount=product.price,
                    status='under_review',
                    tracking_code=new_tracking(),
                    shipping_name=user.full_name,
                    shipping_phone=user.phone,
                    shipping_address=user.address,
                    shipping_city=user.city,
                )
            else:
                order.product = product
                order.product_name = product.name
                order.volume_ml = product.volume_ml
                order.amount = product.price
                order.status = 'under_review'
                order.shipping_name = user.full_name
                order.shipping_phone = user.phone
                order.shipping_address = user.address
                order.shipping_city = user.city
                order.save()

            Payment.objects.create(
                order=order,
                transaction_id=data['transaction_id'],
                sender_number=data['sender_number'],
                sender_name=data['sender_name'],
                screenshot=data['screenshot'],
                status='submitted',
            )
            if user.account_status != 'approved':
                user.account_status = 'under_review'
                user.selected_tier = product
                user.status_note = ''
                user.save()
            elif user.selected_tier_id != product.id:
                user.selected_tier = product
                user.save(update_fields=['selected_tier'])
            Notification.objects.create(
                user=user,
                title='Payment received',
                body=f'We received your {product.name} transfer and will verify it shortly.',
            )

        user.refresh_from_db()
        return Response({
            'order': OrderSerializer(order).data,
            'user': UserSerializer(user).data,
        }, status=201)


class OrderListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        orders = Order.objects.filter(user=request.user)
        return Response(OrderSerializer(orders, many=True).data)


class ParcelView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .tracking import parcel_payload, sync_parcel
        user = request.user
        if user.parcel_tracking_id and not user.parcel_confirmed_at:
            sync_parcel(user, force=request.query_params.get('refresh') == '1')
            user.refresh_from_db()
        return Response(parcel_payload(user))

    def post(self, request):
        from .tracking import TrackError, confirm_receipt, parcel_payload
        try:
            confirm_receipt(request.user)
        except TrackError as exc:
            return Response({'detail': str(exc)}, status=400)
        request.user.refresh_from_db()
        return Response(parcel_payload(request.user))


class WalletView(APIView):
    permission_classes = [ApprovedOnly]

    def get(self, request):
        return Response(wallet_payload(request.user))


class WithdrawView(APIView):
    permission_classes = [ApprovedOnly]

    def post(self, request):
        try:
            amount = Decimal(str(request.data.get('amount'))).quantize(Decimal('0.01'))
        except (InvalidOperation, TypeError):
            return Response({'detail': 'Enter a valid amount.'}, status=400)
        allowed = next_withdrawal_amount(request.user)
        if amount != allowed:
            return Response({'detail': f'Your next withdrawal must be exactly PKR {allowed}.'}, status=400)
        bank_name = (request.data.get('bank_name') or '').strip()
        account_title = (request.data.get('account_title') or '').strip()
        account_number = (request.data.get('account_number') or '').strip()
        if len(bank_name) < 2 or len(account_title) < 2 or len(account_number) < 6:
            return Response({'detail': 'Enter the bank name, account title, and account number.'}, status=400)

        with transaction.atomic():
            wallet, _ = Wallet.objects.get_or_create(user=request.user)
            wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
            if amount > wallet.balance:
                return Response({'detail': 'Amount is higher than your current balance.'}, status=400)
            wallet.balance -= amount
            wallet.save(update_fields=['balance'])
            Withdrawal.objects.create(
                user=request.user,
                amount=amount,
                bank_name=bank_name,
                account_title=account_title,
                account_number=account_number,
                status='pending',
            )
            Notification.objects.create(
                user=request.user,
                title='Withdrawal requested',
                body=f'PKR {amount} is pending. The house will send it to {bank_name}.',
            )
        return Response(wallet_payload(request.user), status=201)


class RewardTransferView(APIView):
    permission_classes = [ApprovedOnly]

    def post(self, request):
        with transaction.atomic():
            wallet, _ = Wallet.objects.get_or_create(user=request.user)
            wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
            if wallet.reward <= 0:
                return Response({'detail': 'No reward to move into the pocket.'}, status=400)
            moved = wallet.reward
            wallet.balance += moved
            wallet.reward = Decimal('0.00')
            wallet.save(update_fields=['balance', 'reward'])
            Notification.objects.create(
                user=request.user,
                title='Reward moved',
                body=f'PKR {moved} moved from ZarSar Reward into your current balance.',
            )
        return Response(wallet_payload(request.user))


class SaleListView(APIView):
    permission_classes = [ApprovedOnly]

    def get(self, request):
        sales = Sale.objects.filter(seller=request.user)
        wallet, _ = Wallet.objects.get_or_create(user=request.user)
        return Response({
            'total_earned': str(wallet.total_earned),
            'count': sales.count(),
            'results': SaleSerializer(sales, many=True).data,
        })


class TaskListView(APIView):
    permission_classes = [ApprovedOnly]

    def get(self, request):
        return Response(task_payload(request.user))


class TaskCompleteView(APIView):
    permission_classes = [ApprovedOnly]

    def post(self, request, pk):
        task = Task.objects.filter(pk=pk, is_active=True).first()
        if task is None:
            return Response({'detail': 'Task not found.'}, status=404)
        open_period, _days = task_window(request.user)
        if not open_period:
            return Response({'detail': 'The 30-day task period has ended.'}, status=400)
        today = timezone.localdate()
        with transaction.atomic():
            _, created = TaskCheck.objects.get_or_create(user=request.user, task=task, day=today)
            if not created:
                return Response({'detail': 'This task is already complete today.'}, status=400)
            paid = pay_daily_if_complete(request.user, today)
            if paid:
                Notification.objects.create(
                    user=request.user,
                    title='Daily task earning',
                    body=f'PKR {daily_task_amount(request.user)} was added to your wallet for today\'s tasks.',
                )
        return Response(task_payload(request.user))


class RankClaimView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        reward = claim_rank_reward(request.user)
        if reward is None:
            return Response({'detail': 'No gift is waiting.'}, status=400)
        request.user.refresh_from_db()
        return Response(UserSerializer(request.user).data)


class CertificateListView(APIView):
    permission_classes = [ApprovedOnly]

    def get(self, request):
        rows = Certificate.objects.filter(user=request.user)
        return Response(CertificateSerializer(rows, many=True).data)


class ReviewListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        rows = Review.objects.filter(status='approved').select_related('user')
        return Response(PublicReviewSerializer(rows, many=True).data)


class MyReviewView(APIView):
    permission_classes = [IsAuthenticated, ApprovedOnly]

    def get(self, request):
        review = Review.objects.filter(user=request.user).first()
        if review is None:
            return Response({'review': None})
        return Response({'review': MemberReviewSerializer(review).data})

    def post(self, request):
        existing = Review.objects.filter(user=request.user).first()
        if existing and existing.status == 'approved':
            return Response({'detail': 'Your review is already live.'}, status=400)
        if existing and existing.status == 'pending':
            return Response({'detail': 'Your review is waiting for house approval.'}, status=400)
        if existing:
            serializer = MemberReviewSerializer(existing, data=request.data)
        else:
            serializer = MemberReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        review = serializer.save(user=request.user, status='pending', status_note='')
        return Response({'review': MemberReviewSerializer(review).data}, status=201)


class NotificationListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = Notification.objects.filter(user=request.user)[:30]
        return Response(NotificationSerializer(rows, many=True).data)


class NotificationReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response(UserSerializer(request.user).data)
