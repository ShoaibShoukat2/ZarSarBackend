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
    Sale,
    Task,
    User,
    UserTask,
    Wallet,
    Withdrawal,
)
from .serializers import (
    CertificateSerializer,
    NotificationSerializer,
    OrderSerializer,
    PaymentInputSerializer,
    ProductSerializer,
    RegisterSerializer,
    SaleSerializer,
    UpdateSerializer,
    UserSerializer,
    WithdrawalSerializer,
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
    return {
        'balance': str(wallet.balance),
        'total_earned': str(wallet.total_earned),
        'total_withdrawn': str(wallet.total_withdrawn),
        'reward': str(wallet.reward),
        'withdrawals': WithdrawalSerializer(withdrawals, many=True).data,
    }


def task_payload(user):
    tasks = Task.objects.filter(is_active=True)
    done = {row.task_id: row for row in UserTask.objects.filter(user=user)}
    payload = []
    for task in tasks:
        row = done.get(task.id)
        payload.append({
            'id': task.id,
            'title': task.title,
            'detail': task.detail,
            'reward': str(task.reward),
            'completed': bool(row and row.completed),
            'completed_at': row.completed_at if row else None,
        })
    return payload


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
        return Response(token_payload(user))


class DemoLoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not CompanySettings.load().demo_login:
            return Response({'detail': 'Preview login is closed.'}, status=400)
        role = (request.data.get('role') or 'member').strip().lower()
        email = 'admin@zarsar.com' if role == 'admin' else 'member@zarsar.com'
        user = User.objects.filter(email=email, is_active=True).first()
        if user is None:
            return Response({'detail': 'Demo accounts are not seeded yet.'}, status=400)
        return Response(token_payload(user))


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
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
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            validate_password(new, user)
        except DjangoValidationError as exc:
            return Response({'new_password': list(exc.messages)}, status=400)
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
        floor = min_withdraw()
        if amount < floor:
            return Response({'detail': f'Minimum withdrawal is PKR {floor}.'}, status=400)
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
        with transaction.atomic():
            row, _ = UserTask.objects.get_or_create(user=request.user, task=task)
            if row.completed:
                return Response({'detail': 'This task is already complete.'}, status=400)
            row.completed = True
            row.completed_at = timezone.now()
            row.save()
            wallet, _ = Wallet.objects.get_or_create(user=request.user)
            wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
            wallet.reward += task.reward
            wallet.save(update_fields=['reward'])
            Notification.objects.create(
                user=request.user,
                title='Task reward',
                body=f'{task.title} added PKR {task.reward} to your ZarSar Reward.',
            )
        return Response(task_payload(request.user))


class CertificateListView(APIView):
    permission_classes = [ApprovedOnly]

    def get(self, request):
        rows = Certificate.objects.filter(user=request.user)
        return Response(CertificateSerializer(rows, many=True).data)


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
