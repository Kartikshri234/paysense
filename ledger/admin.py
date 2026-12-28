from django.contrib import admin
from .models import Account, Category, ImportBatch, MerchantOverride, Transaction


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_essential", "user")
    list_filter = ("is_essential",)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("user", "label", "account_type", "vpa_masked", "last4_masked")


@admin.register(ImportBatch)
class ImportBatchAdmin(admin.ModelAdmin):
    list_display = ("user", "source_type", "status", "total_rows", "imported_count", "duplicate_count", "created_at")
    list_filter = ("source_type", "status")


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "tx_datetime",
        "direction",
        "amount",
        "merchant_clean",
        "category",
        "categorized_by",
        "is_duplicate",
        "is_anomaly",
    )
    list_filter = ("direction", "source", "categorized_by", "is_duplicate", "is_self_transfer", "is_anomaly")
    search_fields = ("merchant_raw", "merchant_clean", "utr")


@admin.register(MerchantOverride)
class MerchantOverrideAdmin(admin.ModelAdmin):
    list_display = ("user", "normalized_merchant", "category", "hit_count")
