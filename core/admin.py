from django.contrib import admin
from .models import AuditEvent, FinancialProfile, FixedCommitment, SavingsGoal


@admin.register(FinancialProfile)
class FinancialProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "monthly_income", "savings_target", "payday_day", "onboarding_completed")


@admin.register(FixedCommitment)
class FixedCommitmentAdmin(admin.ModelAdmin):
    list_display = ("user", "name", "amount", "due_day", "commitment_type", "is_active")
    list_filter = ("commitment_type", "is_active")


@admin.register(SavingsGoal)
class SavingsGoalAdmin(admin.ModelAdmin):
    list_display = ("user", "title", "saved_amount", "target_amount", "target_date", "priority")


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("user", "action", "detail", "created_at")
    list_filter = ("action",)
