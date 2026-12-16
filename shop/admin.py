from django.contrib import admin, messages
from django.utils.html import format_html

from .models import (
    Certificate,
    CompanySettings,
    Notification,
    Order,
    ParcelDelivery,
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
from .services import (
    approve_payment,
    approve_withdrawal,
    reject_payment,
    reject_withdrawal,
    set_order_status,
)


@admin.action(description='Approve selected payments and credit referrers')
def approve_payments(modeladmin, request, queryset):
    done = 0
    for payment_id in queryset.values_list('pk', flat=True):
        if approve_payment(payment_id):
            done += 1
    modeladmin.message_user(request, f'{done} payment(s) approved.')


@admin.action(description='Reject selected payments')
def reject_payments(modeladmin, request, queryset):
    for payment in queryset:
        reject_payment(payment.pk)
    modeladmin.message_user(request, 'Selected payments were rejected.', level=messages.WARNING)


def mark_orders(status, label):
    @admin.action(description=label)
    def action(modeladmin, request, queryset):
        for order in queryset:
            set_order_status(order.pk, status)
        modeladmin.message_user(request, label)

    action.__name__ = f'mark_{status}'
    return action


@admin.action(description='Approve withdrawals')
def approve_withdrawals(modeladmin, request, queryset):
    done = 0
    for item_id in queryset.values_list('pk', flat=True):
        if approve_withdrawal(item_id):
            done += 1
    modeladmin.message_user(request, f'{done} withdrawal(s) approved.')


@admin.action(description='Reject withdrawals and refund the pocket')
def reject_withdrawals(modeladmin, request, queryset):
    done = 0
    for item_id in queryset.values_list('pk', flat=True):
        if reject_withdrawal(item_id):
            done += 1
    modeladmin.message_user(request, f'{done} withdrawal(s) rejected and refunded.', level=messages.WARNING)


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    readonly_fields = ('preview', 'created_at')
    fields = (
        'transaction_id', 'sender_name', 'sender_number', 'status',
        'commission_paid', 'preview', 'created_at',
    )

    def preview(self, obj):
        if obj.screenshot:
            return format_html('<img src="{}" style="height:72px;border-radius:8px" />', obj.screenshot.url)
        return '—'


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('email', 'full_name', 'city', 'status_badge', 'referral_code', 'phone')
    list_filter = ('account_status', 'city')
    search_fields = ('email', 'full_name', 'phone', 'referral_code', 'city')
    readonly_fields = ('referral_code', 'date_joined', 'last_login', 'approved_at', 'parcel_status', 'parcel_location', 'parcel_checked_at', 'parcel_sync_note', 'parcel_confirmed_at')
    fieldsets = (
        (None, {'fields': ('full_name', 'email', 'phone', 'password')}),
        ('Address', {'fields': ('address', 'city')}),
        ('Network', {'fields': ('referral_code', 'referred_by', 'selected_tier')}),
        ('Account', {'fields': ('account_status', 'approved_at', 'status_note', 'notify_orders', 'notify_wallet', 'is_active', 'is_staff')}),
        ('Parcel', {'fields': ('courier', 'parcel_tracking_id', 'parcel_status', 'parcel_location', 'parcel_sync_note', 'parcel_checked_at', 'parcel_confirmed_at')}),
        ('Dates', {'fields': ('date_joined', 'last_login')}),
    )

    @admin.display(description='Status')
    def status_badge(self, obj):
        color = {
            'approved': '#1f7a4d',
            'under_review': '#9a6b24',
            'rejected': '#8d2f2f',
            'pending_payment': '#666',
        }.get(obj.account_status, '#333')
        return format_html('<b style="color:{}">{}</b>', color, obj.get_account_status_display())


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'volume_ml', 'price', 'stock_qty', 'is_active', 'sort_order')
    prepopulated_fields = {'slug': ('name',)}
    search_fields = ('name',)


@admin.register(CompanySettings)
class CompanySettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        ('House', {'fields': ('house_name', 'tagline')}),
        ('Shop', {'fields': ('shop_kicker', 'shop_title', 'shop_lede', 'shop_aside')}),
        ('Login', {'fields': ('login_kicker', 'login_title', 'login_text', 'signup_kicker', 'signup_title', 'signup_text')}),
        ('Payment', {'fields': ('payment_kicker', 'payment_title', 'payment_text')}),
        ('About', {'fields': ('about_intro', 'about_network', 'step_transfer', 'step_dispatch')}),
        ('Bank', {'fields': ('bank_name', 'account_number', 'account_holder', 'whatsapp', 'commission_rate', 'min_withdraw')}),
        ('Courier APIs', {'fields': ('postex_token', 'tcs_token', 'leopards_api_key', 'leopards_api_password', 'trax_api_key')}),
    )

    def has_add_permission(self, request):
        return not CompanySettings.objects.exists()


@admin.register(ParcelDelivery)
class ParcelDeliveryAdmin(admin.ModelAdmin):
    list_display = ('tracking_id', 'user', 'courier', 'location', 'confirmed_at')
    search_fields = ('tracking_id', 'user__email', 'user__full_name', 'location')
    readonly_fields = ('user', 'tracking_id', 'courier', 'status', 'location', 'history', 'confirmed_at')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('tracking_code', 'user', 'product_name', 'amount', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('tracking_code', 'user__email', 'user__full_name', 'shipping_city')
    autocomplete_fields = ('user', 'product')
    inlines = [PaymentInline]
    actions = [
        mark_orders('packed', 'Mark selected orders packed'),
        mark_orders('dispatched', 'Mark selected orders dispatched'),
        mark_orders('delivered', 'Mark selected orders delivered'),
    ]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('transaction_id', 'sender_name', 'order', 'status', 'preview', 'created_at')
    list_filter = ('status',)
    search_fields = ('transaction_id', 'sender_name', 'sender_number', 'order__tracking_code')
    actions = [approve_payments, reject_payments]
    readonly_fields = ('preview', 'created_at')

    @admin.display(description='Receipt')
    def preview(self, obj):
        if obj.screenshot:
            return format_html('<img src="{}" style="height:72px;border-radius:8px" />', obj.screenshot.url)
        return '—'


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ('user', 'balance', 'total_earned', 'total_withdrawn', 'reward')
    search_fields = ('user__email', 'user__full_name')


@admin.register(Withdrawal)
class WithdrawalAdmin(admin.ModelAdmin):
    list_display = ('user', 'amount', 'bank_name', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('user__email', 'account_title', 'account_number')
    actions = [approve_withdrawals, reject_withdrawals]


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = ('seller', 'buyer_name', 'product_name', 'order_amount', 'commission', 'created_at')
    search_fields = ('seller__email', 'buyer_name', 'buyer_city')


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('title', 'reward', 'is_active', 'sort_order')


@admin.register(UserTask)
class UserTaskAdmin(admin.ModelAdmin):
    list_display = ('user', 'task', 'completed', 'completed_at')
    list_filter = ('completed',)


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('user', 'rating', 'status', 'created_at')
    list_filter = ('status', 'rating')
    search_fields = ('user__email', 'user__full_name', 'body')


@admin.register(Certificate)
class CertificateAdmin(admin.ModelAdmin):
    list_display = ('serial', 'holder_name', 'title', 'issued_on')
    search_fields = ('serial', 'holder_name', 'title')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'title', 'is_read', 'created_at')
    list_filter = ('is_read',)
