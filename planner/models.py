from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from ledger.models import Category


class CategoryEstimate(models.Model):
    """User's rough monthly spend guess entered during onboarding."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="category_estimates"
    )
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    estimated_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    min_essential_floor = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "category"], name="unique_user_category_estimate"
            )
        ]

    def __str__(self) -> str:
        return f"{self.category.name}: ₹{self.estimated_amount}"


class MonthlyPlan(models.Model):
    PLAN_MODES = [
        ("optimized", "Constraint Optimized"),
        ("baseline", "50/30/20 Baseline"),
        ("custom", "Custom"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="monthly_plans"
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    mode = models.CharField(max_length=16, choices=PLAN_MODES, default="optimized")
    monthly_income = models.DecimalField(max_digits=12, decimal_places=2)
    fixed_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    savings_target = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discretionary_pool = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    projected_savings = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "-month"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "year", "month"], name="unique_user_monthly_plan"
            )
        ]

    def __str__(self) -> str:
        return f"{self.user.username} {self.year}-{self.month:02d} ({self.mode})"


class CategoryBudget(models.Model):
    plan = models.ForeignKey(MonthlyPlan, on_delete=models.CASCADE, related_name="category_budgets")
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    planned_amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    baseline_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    rationale = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "category"], name="unique_plan_category_budget"
            )
        ]

    def __str__(self) -> str:
        return f"{self.category.name}: ₹{self.planned_amount}"


class DailyVaultEntry(models.Model):
    ENTRY_TYPES = [
        ("lock", "Locked from Daily Underspend"),
        ("manual", "Manual Deposit"),
        ("withdraw", "Withdrawal"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="vault_entries"
    )
    date = models.DateField()
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    entry_type = models.CharField(max_length=16, choices=ENTRY_TYPES, default="lock")
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self) -> str:
        return f"{self.date} {self.entry_type} ₹{self.amount}"


class ModelRun(models.Model):
    """Tracks categorizer retrain runs and regression-guard promotion decisions."""

    version = models.CharField(max_length=40)
    dataset_size = models.PositiveIntegerField(default=0)
    override_count = models.PositiveIntegerField(default=0)
    val_hybrid_f1 = models.FloatField(default=0.0)
    unseen_hybrid_f1 = models.FloatField(default=0.0)
    promoted = models.BooleanField(default=False)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        state = "promoted" if self.promoted else "blocked"
        return f"{self.version} ({state}, val={self.val_hybrid_f1:.3f})"
