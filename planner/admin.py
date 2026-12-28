from django.contrib import admin
from .models import CategoryBudget, CategoryEstimate, DailyVaultEntry, MonthlyPlan


@admin.register(CategoryEstimate)
class CategoryEstimateAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "estimated_amount", "min_essential_floor")


@admin.register(MonthlyPlan)
class MonthlyPlanAdmin(admin.ModelAdmin):
    list_display = ("user", "year", "month", "mode", "monthly_income", "fixed_total", "savings_target")
    list_filter = ("mode", "year", "month")


@admin.register(CategoryBudget)
class CategoryBudgetAdmin(admin.ModelAdmin):
    list_display = ("plan", "category", "planned_amount", "baseline_amount")


@admin.register(DailyVaultEntry)
class DailyVaultEntryAdmin(admin.ModelAdmin):
    list_display = ("user", "date", "entry_type", "amount", "note")
