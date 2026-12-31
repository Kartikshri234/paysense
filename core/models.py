from decimal import Decimal
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class FinancialProfile(models.Model):
    ROLLOVER_CHOICES = [
        ("rollover", "Roll unused daily budget into tomorrow"),
        ("vault", "Move unused daily budget into savings vault"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="financial_profile"
    )
    monthly_income = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    savings_target = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    payday_day = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(28)]
    )
    rollover_preference = models.CharField(
        max_length=16, choices=ROLLOVER_CHOICES, default="rollover"
    )
    # Spread overspend recovery smoothly across upcoming days instead of zeroing out tomorrow.
    recovery_days = models.PositiveSmallIntegerField(
        default=4, validators=[MinValueValidator(1), MaxValueValidator(14)]
    )
    weekend_weight = models.FloatField(
        default=1.35, validators=[MinValueValidator(0.5), MaxValueValidator(3.0)]
    )
    onboarding_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def target_savings_rate(self) -> float:
        if not self.monthly_income:
            return 0.0
        return float((self.savings_target / self.monthly_income) * Decimal("100"))

    def __str__(self) -> str:
        return f"Profile({self.user.username})"


class FixedCommitment(models.Model):
    TYPE_CHOICES = [
        ("rent", "Rent / Hostel"),
        ("bill", "Utility Bill"),
        ("emi", "EMI / Loan"),
        ("sip", "SIP / Investment"),
        ("subscription", "Subscription"),
        ("other", "Other Fixed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fixed_commitments"
    )
    name = models.CharField(max_length=100)
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    due_day = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(28)]
    )
    commitment_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="bill")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_day", "name"]

    def __str__(self) -> str:
        return f"{self.name} (₹{self.amount})"


class SavingsGoal(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="savings_goals"
    )
    title = models.CharField(max_length=100)
    target_amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("1.00"))]
    )
    saved_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    target_date = models.DateField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["priority", "target_date", "title"]

    @property
    def remaining_amount(self) -> Decimal:
        diff = self.target_amount - self.saved_amount
        return diff if diff > 0 else Decimal("0.00")

    @property
    def progress_pct(self) -> float:
        if not self.target_amount:
            return 0.0
        pct = float((self.saved_amount / self.target_amount) * Decimal("100"))
        return min(round(pct, 1), 100.0)

    def __str__(self) -> str:
        return f"{self.title} ({self.progress_pct}%)"


class AuditEvent(models.Model):
    """Tracks security-relevant and data-lifecycle actions per user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="audit_events"
    )
    action = models.CharField(max_length=48, db_index=True)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.user.username}:{self.action}"
