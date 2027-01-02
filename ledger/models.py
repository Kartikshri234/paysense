from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

DEFAULT_CATEGORIES = [
    ("food", "Food & Dining", False, "#e05a47"),
    ("groceries", "Groceries", True, "#2f9e66"),
    ("travel", "Travel & Fuel", True, "#2f6fed"),
    ("bills", "Bills & Utilities", True, "#f59e0b"),
    ("rent", "Rent & Hostel", True, "#6366f1"),
    ("shopping", "Shopping", False, "#ec4899"),
    ("entertainment", "Entertainment", False, "#8b5cf6"),
    ("health", "Health & Medical", True, "#14b8a6"),
    ("education", "Education", True, "#0ea5e9"),
    ("subscriptions", "Subscriptions", False, "#f97316"),
    ("personal", "Personal Care", False, "#84cc16"),
    ("investments", "Investments & SIP", True, "#059669"),
    ("transfers", "Transfers", False, "#64748b"),
    ("income", "Income", False, "#10b981"),
    ("other", "Other", False, "#94a3b8"),
]


class Category(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="custom_categories",
    )
    slug = models.SlugField(max_length=40)
    name = models.CharField(max_length=60)
    is_essential = models.BooleanField(default=False)
    color = models.CharField(max_length=7, default="#64748b")

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "slug"],
                name="unique_user_category_slug",
            )
        ]

    def __str__(self) -> str:
        return self.name


class Account(models.Model):
    ACCOUNT_TYPES = [
        ("bank", "Bank Account"),
        ("upi", "UPI Handle"),
        ("wallet", "Wallet"),
        ("cash", "Cash"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="accounts"
    )
    label = models.CharField(max_length=80)
    account_type = models.CharField(max_length=16, choices=ACCOUNT_TYPES, default="upi")
    vpa_encrypted = models.TextField(blank=True)
    vpa_masked = models.CharField(max_length=120, blank=True)
    last4_encrypted = models.TextField(blank=True)
    last4_masked = models.CharField(max_length=16, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        suffix = f" ({self.last4_masked})" if self.last4_masked else ""
        return f"{self.label}{suffix}"


class ImportBatch(models.Model):
    SOURCES = [
        ("sms", "SMS / Alert Messages"),
        ("csv", "CSV Statement"),
        ("pdf", "PDF Statement"),
        ("eml", "Email Alert (.eml)"),
        ("gmail", "Gmail Bank Alerts"),
        ("manual", "Manual Entry"),
    ]
    STATUSES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="import_batches"
    )
    source_type = models.CharField(max_length=16, choices=SOURCES)
    filename = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=16, choices=STATUSES, default="pending")
    total_rows = models.PositiveIntegerField(default=0)
    imported_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.source_type}:{self.status} ({self.imported_count}/{self.total_rows})"


class Transaction(models.Model):
    DIRECTIONS = [
        ("debit", "Debit"),
        ("credit", "Credit"),
    ]
    CATEGORIZED_BY = [
        ("manual", "Manual"),
        ("override", "User Override"),
        ("ml", "ML Model"),
        ("rule", "Keyword Rule"),
    ]
    SOURCES = [
        ("manual", "Manual"),
        ("sms", "SMS Alert"),
        ("csv", "CSV"),
        ("pdf", "PDF Statement"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="transactions"
    )
    account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    import_batch = models.ForeignKey(
        ImportBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    direction = models.CharField(max_length=10, choices=DIRECTIONS, default="debit")
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    tx_datetime = models.DateTimeField(db_index=True)
    merchant_raw = models.CharField(max_length=255)
    merchant_clean = models.CharField(max_length=160, db_index=True)
    vpa_encrypted = models.TextField(blank=True)
    vpa_masked = models.CharField(max_length=120, blank=True)
    utr = models.CharField(max_length=64, blank=True, db_index=True)
    source = models.CharField(max_length=16, choices=SOURCES, default="manual")
    raw_text = models.TextField(blank=True)
    dedup_hash = models.CharField(max_length=64, db_index=True)

    is_duplicate = models.BooleanField(default=False)
    is_self_transfer = models.BooleanField(default=False)
    is_refund = models.BooleanField(default=False)
    is_reimbursed = models.BooleanField(default=False)
    paired_transaction = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="paired_by",
    )
    is_anomaly = models.BooleanField(default=False)
    anomaly_score = models.FloatField(null=True, blank=True)
    anomaly_reason = models.CharField(max_length=255, blank=True)

    ml_confidence = models.FloatField(null=True, blank=True)
    categorized_by = models.CharField(max_length=16, choices=CATEGORIZED_BY, default="manual")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-tx_datetime", "-id"]
        indexes = [
            models.Index(fields=["user", "tx_datetime"]),
            models.Index(fields=["user", "direction", "is_duplicate", "is_self_transfer"]),
            models.Index(fields=["user", "utr"]),
        ]

    @property
    def counts_as_spend(self) -> bool:
        return (
            self.direction == "debit"
            and not self.is_duplicate
            and not self.is_self_transfer
            and not self.is_refund
            and not self.is_reimbursed
        )

    def __str__(self) -> str:
        sign = "-" if self.direction == "debit" else "+"
        return f"{sign}₹{self.amount} {self.merchant_clean} ({self.tx_datetime:%Y-%m-%d})"


class MerchantOverride(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="merchant_overrides"
    )
    normalized_merchant = models.CharField(max_length=160)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    hit_count = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "normalized_merchant"],
                name="unique_user_merchant_override",
            )
        ]

    def __str__(self) -> str:
        return f"{self.normalized_merchant} -> {self.category.slug}"


class GmailConnection(models.Model):
    DEFAULT_QUERY = (
        "(UPI OR debited OR credited OR PhonePe OR GPay OR Paytm OR HDFC OR ICICI OR SBI OR Axis) "
        "newer_than:30d"
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="gmail_connection"
    )
    email = models.EmailField(blank=True)
    access_token_encrypted = models.TextField(blank=True)
    refresh_token_encrypted = models.TextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_query = models.CharField(max_length=255, default=DEFAULT_QUERY)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"GmailConnection({self.user.username}: {self.email or 'pending'})"
